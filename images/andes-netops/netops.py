"""
ANDES CARGO - netops-api
API REST de automatizacion y operacion de red (NOC, VLAN 99).

- Plano de gestion: SSH hacia la loopback de cada router (permitido solo desde el NOC por nftables)
  ejecutando `vtysh -c "... json"` (FRR expone su estado en JSON) y `swanctl`.
- Plano de monitoreo: API HTTP de Prometheus.
- Receptor de alertas de Alertmanager (webhook) con registro de marcas de tiempo -> evidencia de MTTD.

Docs interactivas (Swagger): http://localhost:8000/docs
"""
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request

INVENTORY = json.loads(Path(os.getenv("INVENTORY", "/etc/netops/inventory.json")).read_text())
ROUTERS = INVENTORY["routers"]          # nombre -> {mgmt, site, tunnels:{iface: cost}}
PROM = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090")
_KEY_SRC = Path(os.getenv("SSH_KEY", "/keys/id_ed25519"))
SSH_KEY = "/tmp/netops_id_ed25519"           # copia con permisos 600 (el bind desde Windows llega como 0777)
if _KEY_SRC.exists():
    Path(SSH_KEY).write_bytes(_KEY_SRC.read_bytes())
    os.chmod(SSH_KEY, 0o600)
BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "/backups"))
ALERT_LOG = Path(os.getenv("ALERT_LOG", "/backups/alertas.jsonl"))

app = FastAPI(title="ANDES CARGO - netops-api", version="1.0",
              description="Automatizacion de routers FRR y consulta del monitoreo")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def router_or_404(r: str) -> dict:
    if r not in ROUTERS:
        raise HTTPException(404, f"router desconocido; use uno de {sorted(ROUTERS)}")
    return ROUTERS[r]


async def ssh(router: str, command: str, timeout: float = 10) -> str:
    """Ejecuta un comando en el router por SSH (llave ed25519, usuario root)."""
    host = ROUTERS[router]["mgmt"]
    proc = await asyncio.create_subprocess_exec(
        "ssh", "-i", SSH_KEY, "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=4", "-o", "LogLevel=ERROR", f"root@{host}", command,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise HTTPException(504, f"{router}: tiempo de espera SSH agotado")
    if proc.returncode != 0:
        raise HTTPException(502, f"{router}: {err.decode().strip() or 'error SSH'}")
    return out.decode()


async def vtysh_json(router: str, show: str):
    return json.loads(await ssh(router, f"vtysh -c '{show} json'") or "{}")


async def prom_query(q: str):
    # trust_env=False: Containerlab inyecta NO_PROXY con prefijos IPv6 que httpx no sabe interpretar
    async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
        r = await c.get(f"{PROM}/api/v1/query", params={"query": q})
        r.raise_for_status()
        return r.json()["data"]["result"]


# ----------------------------------------------------------------- consultas
@app.get("/status", summary="Salud por sede (desde Prometheus)")
async def status():
    gw = await prom_query('probe_success{job="icmp", rol="gateway"}')
    tun = await prom_query("andes_ipsec_sa_up")
    bgp = await prom_query("frr_bgp_peer_state")
    app_ok = await prom_query('probe_success{job="http"}')
    sedes = {}
    for m in gw:
        s = m["metric"].get("site", "?")
        sedes.setdefault(s, {"gateways": {}, "ok": True})
        up = m["value"][1] == "1"
        sedes[s]["gateways"][m["metric"]["instance"]] = up
        sedes[s]["ok"] &= up
    return {
        "ts": now(),
        "sedes": sedes,
        "tuneles_ipsec": {f'{m["metric"].get("router")}/{m["metric"]["conn"]}': m["value"][1] == "1" for m in tun},
        "bgp": {f'{m["metric"].get("router")}->{m["metric"].get("peer")}': m["value"][1] == "1" for m in bgp},
        "app_guias": all(m["value"][1] == "1" for m in app_ok) if app_ok else False,
    }


@app.get("/routers", summary="Inventario")
def routers():
    return ROUTERS


@app.get("/routers/{r}/ospf", summary="Vecinos y rutas OSPFv2/OSPFv3")
async def ospf(r: str):
    router_or_404(r)
    neigh, routes, neigh6 = await asyncio.gather(
        vtysh_json(r, "show ip ospf neighbor"), vtysh_json(r, "show ip route ospf"),
        vtysh_json(r, "show ipv6 ospf6 neighbor"))
    vecinos = [{"router_id": rid, "estado": n[0].get("nbrState", n[0].get("state")),
                "interfaz": n[0].get("ifaceName"), "direccion": n[0].get("ifaceAddress")}
               for rid, n in neigh.get("neighbors", {}).items()]
    rutas = {p: [{"via": nh.get("ip"), "interfaz": nh.get("interfaceName")}
                 for nh in v[0].get("nexthops", [])] for p, v in routes.items() if v[0].get("selected")}
    return {"router": r, "ospfv2_vecinos": vecinos, "ospfv3_vecinos": neigh6.get("neighbors", neigh6),
            "rutas_ospf": rutas}


@app.get("/routers/{r}/bgp", summary="Sesiones BGP")
async def bgp(r: str):
    router_or_404(r)
    s = await vtysh_json(r, "show bgp ipv4 unicast summary")
    peers = s.get("peers", {})
    return {"router": r, "as": s.get("as"),
            "peers": {p: {"as": v.get("remoteAs"), "estado": v.get("state"),
                          "prefijos_recibidos": v.get("pfxRcd"), "uptime": v.get("peerUptime")}
                      for p, v in peers.items()}}


SA_RE = re.compile(r"^([\w-]+): #\d+, (\w+), IKEv2.*$", re.M)
CHILD_RE = re.compile(r"^\s+([\w-]+): #\d+, reqid \d+, (\w+), (\w+), ESP:([\w-]+)", re.M)


@app.get("/tunnels", summary="Estado de las SA IPsec en todos los routers")
async def tunnels():
    async def one(r):
        try:
            txt = await ssh(r, "swanctl --list-sas")
            return r, {"ike": dict(SA_RE.findall(txt)),
                       "child": [{"nombre": c[0], "estado": c[1], "modo": c[2], "cifrado": c[3]}
                                 for c in CHILD_RE.findall(txt)]}
        except HTTPException as e:
            return r, {"error": e.detail}
    return dict(await asyncio.gather(*(one(r) for r in ROUTERS if ROUTERS[r]["tunnels"])))


# ----------------------------------------------------------------- acciones
@app.post("/routers/{r}/drain", summary="Drenar un tunel (mantenimiento sin corte)")
async def drain(r: str, tunel: str, costo: int = 1000):
    """Sube el costo OSPFv2/OSPFv3 del tunel para que el trafico migre al camino alterno
    ANTES de una intervencion; asi la conmutacion es ordenada y sin perdida."""
    info = router_or_404(r)
    if tunel not in info["tunnels"]:
        raise HTTPException(404, f"{r} no tiene el tunel {tunel}; tuneles: {list(info['tunnels'])}")
    await ssh(r, f"vtysh -c 'conf t' -c 'interface {tunel}' -c 'ip ospf cost {costo}' -c 'ipv6 ospf6 cost {costo}'")
    return {"ts": now(), "router": r, "tunel": tunel, "costo": costo, "accion": "drain"}


@app.post("/routers/{r}/undrain", summary="Restaurar el costo de diseno del tunel")
async def undrain(r: str, tunel: str):
    info = router_or_404(r)
    if tunel not in info["tunnels"]:
        raise HTTPException(404, f"{r} no tiene el tunel {tunel}")
    c = info["tunnels"][tunel]
    await ssh(r, f"vtysh -c 'conf t' -c 'interface {tunel}' -c 'ip ospf cost {c}' -c 'ipv6 ospf6 cost {c}'")
    return {"ts": now(), "router": r, "tunel": tunel, "costo": c, "accion": "undrain"}


@app.post("/backup", summary="Respaldar la configuracion de todos los routers")
async def backup():
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = BACKUP_DIR / ts
    d.mkdir(parents=True, exist_ok=True)

    async def one(r):
        try:
            cfg = await ssh(r, "vtysh -c 'show running-config'")
            (d / f"{r}.conf").write_text(cfg)
            return r, "ok"
        except HTTPException as e:
            return r, f"error: {e.detail}"
    return {"ts": now(), "directorio": str(d), "resultado": dict(await asyncio.gather(*(one(r) for r in ROUTERS)))}


# ----------------------------------------------------------------- alertas (webhook)
@app.post("/alerts", summary="Webhook de Alertmanager")
async def alerts_in(req: Request):
    body = await req.json()
    recibido = now()
    with ALERT_LOG.open("a") as f:
        for a in body.get("alerts", []):
            f.write(json.dumps({"recibido": recibido, "estado": a.get("status"),
                                "alerta": a["labels"].get("alertname"), "labels": a["labels"],
                                "inicio": a.get("startsAt"), "fin": a.get("endsAt"),
                                "resumen": a.get("annotations", {}).get("summary")}) + "\n")
    return {"ok": True}


@app.get("/alerts", summary="Historial de alertas recibidas")
def alerts_log(limite: int = 50):
    if not ALERT_LOG.exists():
        return []
    lines = ALERT_LOG.read_text().strip().splitlines()[-limite:]
    return [json.loads(x) for x in lines]
