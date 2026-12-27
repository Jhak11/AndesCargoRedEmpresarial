"""
ANDES CARGO - controlador SD-WAN basico (NOC, VLAN 99).

- Plano de control (este programa): decide por que tunel va cada sede con doble ISP.
- Plano de datos (routers FRR): reenvia y cifra. Si el controlador cae, la red sigue con la ultima decision
  y BFD/OSPF continuan resolviendo los cortes totales.

Cada ciclo mide TODOS los tuneles de la sede con ping marcado AF31 (la clase de app-guias) y compara con el SLA:
  - el tunel preferido incumple CICLOS_SALIR veces seguidas y el alterno cumple  -> desvia (sube el costo OSPF)
  - el preferido vuelve a cumplir CICLOS_VOLVER veces seguidas                   -> regresa
  - perdida total: no actua; ese caso es de BFD (menos de 1 s)
El costo se cambia en los DOS extremos del tunel para que ida y vuelta usen el mismo camino.

API: http://localhost:8011/docs     Metricas: /metrics
"""
import asyncio
import json
import os
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

SLA = {"rtt_ms": 100.0, "jitter_ms": 30.0, "perdida_pct": 5.0}      # clase app-guias
CICLOS_SALIR, CICLOS_VOLVER, COSTO_DESVIO = 2, 5, 1000
PINGS, INTERVALO = 20, 0.1                                          # ~2 s por medicion

ROUTERS = json.loads(Path("/etc/netops/inventory.json").read_text())["routers"]
KEY = "/tmp/sdwan_id"
Path(KEY).write_bytes(Path("/keys/id_ed25519").read_bytes())
os.chmod(KEY, 0o600)

activo = True
eventos = deque(maxlen=200)
SEDES = {}
for r, d in ROUTERS.items():
    tun = sorted(d["tunnel_detail"], key=lambda t: t["cost"])
    if d["site"] != "hq" and len(tun) > 1:
        SEDES[r] = {"site": d["site"], "tuneles": tun, "pref": tun[0]["name"], "elegido": tun[0]["name"],
                    "malos": 0, "buenos": 0, "medidas": {}, "ciclo": None}


def evento(router, txt):
    e = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "router": router, "evento": txt}
    eventos.append(e)
    print(json.dumps(e, ensure_ascii=False), flush=True)


async def ssh(router, cmd, timeout=12):
    # ControlMaster: una sola sesion SSH reutilizada (medir cada 2 s no abre conexiones nuevas)
    p = await asyncio.create_subprocess_exec(
        "ssh", "-i", KEY, "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=4", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=3",
        "-o", "ControlMaster=auto", "-o", f"ControlPath=/tmp/cm-{router}", "-o", "ControlPersist=60",
        f"root@{ROUTERS[router]['mgmt']}", cmd,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise RuntimeError(f"{router}: SSH sin respuesta")
    if p.returncode:
        raise RuntimeError(f"{router}: SSH codigo {p.returncode}")
    return out.decode()


def otro_extremo(router, tunel):
    peer = next(t["peer"] for t in ROUTERS[router]["tunnel_detail"] if t["name"] == tunel)
    remoto = next(t for t in ROUTERS[peer]["tunnel_detail"] if t["name"] == tunel)
    return peer, remoto["ip"]


async def medir(router):
    s = SEDES[router]
    cmd = "; ".join(f"(ping -n -q -Q 0x68 -I {t['name']} -c {PINGS} -i {INTERVALO} -W 1 {otro_extremo(router, t['name'])[1]}"
                    f" | sed 's/^/{t['name']} /') &" for t in s["tuneles"]).replace("&;", "&") + " wait"
    out = await ssh(router, cmd)
    for t in s["tuneles"]:
        txt = "\n".join(x for x in out.splitlines() if x.startswith(t["name"] + " "))
        loss = re.search(r"([\d.]+)% packet loss", txt)
        rtt = re.search(r"= [\d.]+/([\d.]+)/[\d.]+/([\d.]+)", txt)
        m = {"perdida_pct": float(loss.group(1)) if loss else 100.0,
             "rtt_ms": float(rtt.group(1)) if rtt else None, "jitter_ms": float(rtt.group(2)) if rtt else None}
        m["caido"] = rtt is None
        m["cumple_sla"] = not m["caido"] and all(m[k] <= SLA[k] for k in SLA)
        s["medidas"][t["name"]] = m


async def costo(router, tunel, c):
    async def uno(r):
        await ssh(r, f"vtysh -c 'conf t' -c 'interface {tunel}' -c 'ip ospf cost {c}' -c 'ipv6 ospf6 cost {c}'")
    await asyncio.gather(uno(router), uno(otro_extremo(router, tunel)[0]))


async def elegir(router, tunel, motivo):
    s = SEDES[router]
    pref = s["tuneles"][0]
    await costo(router, pref["name"], pref["cost"] if tunel == pref["name"] else COSTO_DESVIO)
    evento(router, f"{s['elegido']} -> {tunel}: {motivo}")
    s.update(elegido=tunel, malos=0, buenos=0)


async def ciclo(router):
    s = SEDES[router]
    await medir(router)
    s["ciclo"] = time.time()
    pref, alt = s["pref"], s["tuneles"][1]["name"]
    m, a = s["medidas"][pref], s["medidas"][alt]
    s["buenos"] = s["buenos"] + 1 if m["cumple_sla"] else 0
    s["malos"] = s["malos"] + 1 if not m["cumple_sla"] and not m["caido"] else 0
    if not activo:
        return
    if s["elegido"] == pref and s["malos"] >= CICLOS_SALIR and a["cumple_sla"]:
        await elegir(router, alt, f"RTT {m['rtt_ms']} ms, jitter {m['jitter_ms']} ms, perdida {m['perdida_pct']} %")
    elif s["elegido"] != pref and s["buenos"] >= CICLOS_VOLVER:
        await elegir(router, pref, f"SLA recuperado durante {CICLOS_VOLVER} ciclos (RTT {m['rtt_ms']} ms)")


async def bucle(router):
    listo = False
    while True:
        try:
            if not listo:                  # al arrancar, vuelve a los costos de diseno
                await costo(router, SEDES[router]["pref"], SEDES[router]["tuneles"][0]["cost"])
                listo = True
                evento(router, "controlador en linea")
            await ciclo(router)
        except Exception as e:  # noqa: sin gestion no hay decision; BFD/OSPF siguen protegiendo
            print(f"{router}: {e}", flush=True)
        await asyncio.sleep(0.5)


@asynccontextmanager
async def vida(_):
    tareas = [asyncio.create_task(bucle(r)) for r in SEDES]
    yield
    for t in tareas:
        t.cancel()

app = FastAPI(title="ANDES CARGO - controlador SD-WAN", version="1.0", lifespan=vida)


@app.get("/sdwan", summary="Tunel elegido y mediciones por sede")
def estado():
    return {"activo": activo, "sla": SLA, "sedes": {r: {k: s[k] for k in ("site", "pref", "elegido", "medidas", "ciclo")}
                                                   for r, s in SEDES.items()}}


@app.post("/sdwan/modo", summary="Activar o pausar las decisiones (sigue midiendo)")
async def modo(activar: bool):
    global activo
    if activar and not activo:             # decide solo con mediciones tomadas desde ahora
        for s in SEDES.values():
            s.update(malos=0, buenos=0)
    activo = activar
    if not activar:                        # en pausa la red queda con los costos de diseno
        for r, s in SEDES.items():
            if s["elegido"] != s["pref"]:
                await elegir(r, s["pref"], "controlador en pausa")
    return {"activo": activo}


@app.get("/sdwan/eventos", summary="Historial de decisiones")
def historial():
    return list(eventos)


@app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
def metrics():
    o = []
    for r, s in SEDES.items():
        if not s["ciclo"] or time.time() - s["ciclo"] > 30:
            continue                       # sin mediciones recientes no se publica un dato viejo
        for t in s["tuneles"]:
            m = s["medidas"].get(t["name"])
            lb = f'{{site="{s["site"]}",tunel="{t["name"]}",isp="{t["isp"]}"}}'
            if m["rtt_ms"] is not None:
                o += [f"andes_sdwan_rtt_ms{lb} {m['rtt_ms']}", f"andes_sdwan_jitter_ms{lb} {m['jitter_ms']}"]
            o += [f"andes_sdwan_perdida_pct{lb} {m['perdida_pct']}", f"andes_sdwan_sla_ok{lb} {int(m['cumple_sla'])}",
                  f"andes_sdwan_elegido{lb} {int(s['elegido'] == t['name'])}"]
    return "\n".join(o) + "\n"
