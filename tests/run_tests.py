#!/usr/bin/env python3
"""
ANDES CARGO - Bateria de pruebas PR-01 ... PR-16 (v2: EtherChannel, QoS y SD-WAN).

Uso (desde la raiz del proyecto, con el laboratorio desplegado):
    python tests/run_tests.py andes                 # todas las pruebas sobre la solucion
    python tests/run_tests.py andes PR-05 PR-09     # solo algunas

Cada prueba registra: condicion inicial, procedimiento, resultado esperado, evidencia y resultado medido.
Salida: results/<perfil>/<fecha-hora>/resultados.json, resumen.md y evidencias/*.txt
"""
import json
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("PR") else "andes"
ONLY = [a for a in sys.argv[1:] if a.startswith("PR")]
INV = json.loads((ROOT / "configs" / PROFILE / "inventory.json").read_text(encoding="utf-8"))
SEC = PROFILE == "andes"
H = INV["hosts"]
APP, APP6, DB, INET = INV["services"]["app"], INV["services"]["app6"], INV["services"]["db"], INV["services"]["inet"]
LAB = "andes2"
PROM = "http://127.0.0.1:9091"
NETOPS = "http://127.0.0.1:8010"
SDWAN = "http://127.0.0.1:8011"
# Estas pruebas miden mecanismos de la v1 (BFD, alertas, enlace degradado). Con SD-WAN activo el desvio
# cambiaria lo que se mide, asi que se pausa y se reactiva al terminar.
PAUSAR_SDWAN = {"PR-05", "PR-08", "PR-12", "PR-14"}
OUT = ROOT / "results" / PROFILE / datetime.now().strftime("%Y%m%d-%H%M%S") if not ONLY else \
    ROOT / "results" / PROFILE / (datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + "_".join(ONLY))
(OUT / "evidencias").mkdir(parents=True, exist_ok=True)
CLIENT = "noc" if SEC else "pc-hq-adm"       # equipo de pruebas en la sede central


# ----------------------------------------------------------------------------- utilidades
def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def cname(node):
    return f"clab-{LAB}-{node}"


def dx(node, cmd, timeout=90):
    """docker exec <nodo> sh -c <cmd>  -> (rc, salida)"""
    try:
        p = subprocess.run(["docker", "exec", cname(node), "sh", "-c", cmd], capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def dx_bg(node, cmd):
    return subprocess.Popen(["docker", "exec", cname(node), "sh", "-c", cmd], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")


def evid(name, text):
    (OUT / "evidencias" / f"{name}.txt").write_text(text, encoding="utf-8")
    return f"evidencias/{name}.txt"


def http(method, url, timeout=30):
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode()
            return r.status, json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:  # noqa
        return 0, str(e)


def wan(router, isp="isp-a"):
    return next(w for w in INV["routers"][router]["wan"] if w["isp"] == isp)


def cut(isp, iface, how="loss 100%"):
    return dx(isp, f"tc qdisc replace dev {iface} root netem {how}")


def restore(isp, iface):
    return dx(isp, f"tc qdisc del dev {iface} root 2>/dev/null; true")


def ping_series(node, dst, seconds, interval=0.1, v6=False):
    # -c (no -w): con -w, iputils termina antes de tiempo si recibe errores ICMP (host inalcanzable)
    return dx_bg(node, f"ping {'-6 ' if v6 else ''}-D -n -i {interval} -W 1 -c {int(seconds / interval)} {dst}")


def outage(proc, interval=0.1):
    """Analiza la salida de ping: perdida total y corte mas largo (s), a partir de los icmp_seq."""
    out, _ = proc.communicate()
    seqs = [int(m) for m in re.findall(r"icmp_seq=(\d+)", out)]
    m = re.search(r"(\d+) packets transmitted, (\d+) received", out)
    sent, recv = (int(m.group(1)), int(m.group(2))) if m else (0, len(seqs))
    gaps = [b - a - 1 for a, b in zip(seqs, seqs[1:])]
    if seqs and sent:
        gaps += [seqs[0] - 1, sent - seqs[-1]]
    longest = max(gaps) if gaps else sent
    return {"enviados": sent, "recibidos": recv, "perdidos": sent - recv,
            "perdida_pct": round(100 * (sent - recv) / sent, 1) if sent else 100.0,
            "corte_max_s": round(longest * interval, 2), "_raw": out}


def probe_series(node, seconds, cmd, interval=0.25):
    """Conexiones NUEVAS repetidas (tests/probe.py) -> mide disponibilidad del servicio, no de una sesion."""
    subprocess.run(["docker", "cp", str(ROOT / "tests" / "probe.py"), f"{cname(node)}:/tmp/probe.py"],
                   capture_output=True)
    return dx_bg(node, f"python3 /tmp/probe.py {seconds} {interval} {cmd}")


def probe_outage(proc):
    out, _ = proc.communicate()
    ev = [(float(t), s == "OK") for t, s in (l.split() for l in out.splitlines() if l.endswith(("OK", "FAIL")))]
    longest, start = 0.0, None
    for t, ok in ev:
        if not ok and start is None:
            start = t
        elif ok and start is not None:
            longest, start = max(longest, t - start), None
    if start is not None and ev:
        longest = max(longest, ev[-1][0] - start)
    fails = sum(1 for _, ok in ev if not ok)
    return {"intentos": len(ev), "fallidos": fails, "corte_max_s": round(longest, 2), "_raw": out}


def prom_alerts():
    st, d = http("GET", f"{PROM}/api/v1/alerts", 5)
    return d["data"]["alerts"] if st == 200 else []


def alert_firing(name, **labels):
    for a in prom_alerts():
        if a["state"] == "firing" and a["labels"].get("alertname") == name and \
                all(a["labels"].get(k) == v for k, v in labels.items()):
            return True
    return False


def sdwan_modo(activar):
    st, d = http("POST", f"{SDWAN}/sdwan/modo?activar={str(activar).lower()}")
    assert st == 200, f"controlador SD-WAN no responde: {d}"


def lat_series(node, seconds, interval=0.1):
    """Tiempo de respuesta de app-guias (conexion TCP + HTTP) visto por el usuario."""
    subprocess.run(["docker", "cp", str(ROOT / "tests" / "latencia.py"), f"{cname(node)}:/tmp/latencia.py"], capture_output=True)
    return dx_bg(node, f"python3 /tmp/latencia.py {seconds} {interval} {APP} 8080 /health")


def lat_stats(proc, desde=0.0):
    out, _ = proc.communicate()
    ev = [l.split() for l in out.splitlines() if len(l.split()) == 2]
    ev = [(float(a), None if b == "FAIL" else float(b)) for a, b in ev if float(a) >= desde]
    ms = sorted(v for _, v in ev if v is not None)
    q = lambda f: round(ms[min(len(ms) - 1, int(f * len(ms)))], 1) if ms else None
    return {"n": len(ev), "fallidos": len(ev) - len(ms), "p50_ms": q(.5), "p95_ms": q(.95), "max_ms": ms[-1] if ms else None,
            "_raw": out, "_ev": ev}


RESULTS = []


def test(pid, problema, titulo):
    def deco(fn):
        fn.meta = (pid, problema, titulo)
        return fn
    return deco


def record(fn):
    pid, prob, title = fn.meta
    print(f"\n=== {pid} [{prob}] {title}")
    t0 = time.time()
    pausa = pid in PAUSAR_SDWAN
    if pausa:
        sdwan_modo(False)
    try:
        r = fn()
    except Exception as e:  # noqa
        r = {"veredicto": "ERROR", "detalle": repr(e)}
    finally:
        if pausa:
            sdwan_modo(True)
    r.update({"id": pid, "problema": prob, "titulo": title, "perfil": PROFILE,
              "inicio": datetime.fromtimestamp(t0, timezone.utc).isoformat(timespec="seconds"),
              "duracion_s": round(time.time() - t0, 1)})
    for k in list(r):
        if isinstance(r[k], dict):
            for x in [r[k]] + [v for v in r[k].values() if isinstance(v, dict)]:
                x.pop("_raw", None)
                x.pop("_ev", None)
    RESULTS.append(r)
    print(f"    -> {r.get('veredicto')}: {r.get('resultado', '')}")


# ----------------------------------------------------------------------------- pruebas
@test("PR-01", "P1", "Confidencialidad del trafico entre sedes (captura en el ISP)")
def pr01():
    marca = "CONFIDENCIAL-ANDES-" + datetime.now().strftime("%H%M%S")
    isp_if = wan("r-aqp")["isp_iface"]
    cap = dx_bg("isp-a", f"timeout 10 tcpdump -nn -A -s0 -i {isp_if} 2>&1")
    time.sleep(2)
    body = json.dumps({"origen": "AQP", "destino": "LIM", "remitente": marca, "destinatario": "cliente", "peso_kg": 3})
    rc, resp = dx("pc-aqp-adm", f"curl -s -m5 -XPOST http://{APP}:8080/guias -H 'content-type: application/json' -d '{body}'")
    out, _ = cap.communicate()
    esp = len(re.findall(r" ESP\(spi", out))
    gre = len(re.findall(r"GREv0", out))
    visible = marca in out
    ok = not visible and esp > 0          # el veredicto evalua si P1 esta resuelto (en la linea base no lo esta)
    return {"condicion": "pc-aqp-adm registra una guia en app-guias (HQ); captura en ISP-A hacia Arequipa",
            "esperado": "solo ESP; el contenido no es legible" if SEC else "contenido legible (linea base)",
            "resultado": f"dato sensible visible en el ISP: {'SI' if visible else 'NO'}; paquetes ESP={esp}, GRE en claro={gre}",
            "respuesta_app": resp[:120], "marca": marca, "paquetes_esp": esp, "paquetes_gre_claro": gre,
            "dato_visible": visible, "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-01_captura_isp", out)}


@test("PR-02", "P1", "Estado de las SA IPsec y tiempo de restablecimiento del tunel")
def pr02():
    if not SEC:
        return {"resultado": "La linea base no tiene IPsec: 0 tuneles cifrados", "tuneles": 0, "veredicto": "NO CUMPLE"}
    txt, total = "", 0
    for r in INV["routers"]:
        _, o = dx(r, "swanctl --list-sas")
        txt += f"##### {r}\n{o}\n"
        total += len(set(re.findall(r"^([\w-]+): #\d+, ESTABLISHED, IKEv2", o, re.M)))   # extremos unicos
    algos = sorted(set(re.findall(r"ESP:(\S+)", txt)))
    ike = sorted(set(re.findall(r"(AES_GCM\S+/PRF\S+/\S+)", txt)))
    dx("r-aqp", "swanctl --terminate --ike t2-r-hq1 >/dev/null 2>&1")
    t0 = time.time()
    dx("pc-aqp-ops", f"ping -c3 -W1 {APP} >/dev/null")            # trafico que dispara la renegociacion (trap)
    rest = None
    while time.time() - t0 < 30:
        _, o = dx("r-aqp", "swanctl --list-sas --ike t2-r-hq1")
        if "ESTABLISHED" in o and "INSTALLED" in o:
            rest = round(time.time() - t0, 2)
            break
        time.sleep(0.25)
    return {"condicion": "laboratorio estable", "esperado": "12 extremos de tunel ESTABLISHED (6 tuneles)",
            "resultado": f"{total} SA IKE establecidas; IKE={ike}; ESP={algos}; T2 se restablecio en {rest} s",
            "sa_ike": total, "ike": ike, "esp": algos, "restablecimiento_s": rest,
            "veredicto": "CUMPLE" if total == 12 and rest else "NO CUMPLE", "evidencia": evid("PR-02_swanctl", txt)}


@test("PR-03", "P1", "Rendimiento: throughput HQ -> Arequipa (overhead del cifrado)")
def pr03():
    srv = H["pc-aqp-adm"]["ip4"]
    dx("pc-aqp-adm", "pkill iperf3; iperf3 -s -D")
    time.sleep(1)
    _, tcp = dx(CLIENT, f"iperf3 -c {srv} -t 8 -J", 60)
    _, udp = dx(CLIENT, f"iperf3 -c {srv} -u -b 20M -t 5 -J", 60)
    dx("pc-aqp-adm", "pkill iperf3")
    try:
        t = json.loads(tcp)["end"]
        mbps = round(t["sum_received"]["bits_per_second"] / 1e6, 1)
        retr = t["sum_sent"].get("retransmits")
        u = json.loads(udp)["end"]["sum"]
        jit, lost = round(u["jitter_ms"], 3), round(u["lost_percent"], 2)
    except Exception:  # noqa
        return {"veredicto": "ERROR", "resultado": tcp[:200]}
    return {"condicion": f"iperf3 {CLIENT} -> pc-aqp-adm ({'GRE+IPsec' if SEC else 'GRE sin cifrar'})",
            "esperado": "medicion de referencia; se compara la solucion con la linea base",
            "resultado": f"TCP {mbps} Mbps (retransmisiones {retr}); UDP 20 Mbps: jitter {jit} ms, perdida {lost} %",
            "tcp_mbps": mbps, "retransmisiones": retr, "udp_jitter_ms": jit, "udp_perdida_pct": lost,
            "veredicto": "MEDIDO", "evidencia": evid("PR-03_iperf3", tcp + "\n\n" + udp)}


@test("PR-04", "P2", "Falla del gateway de la sede central (R-HQ1)")
def pr04():
    p = ping_series("pc-hq-adm", INET, 16)
    time.sleep(4)
    t_fail = now()
    dx("r-hq1", "ip link set eth2 down")
    p_res = outage(p)
    dx("r-hq1", "ip link set eth2 up")
    time.sleep(8)                        # reconvergencia (VRRP preempt)
    ok = p_res["corte_max_s"] < 5 and p_res["recibidos"] > 0 and p_res["perdidos"] < 60
    return {"condicion": "ping cada 100 ms pc-hq-adm -> Internet; se desconecta la LAN de R-HQ1 a los 4 s",
            "esperado": "VRRP: R-HQ2 asume la IP virtual en < 3 s" if SEC else "sin gateway alterno: corte total",
            "falla": t_fail, "ping": p_res,
            "resultado": f"corte maximo {p_res['corte_max_s']} s, perdidos {p_res['perdidos']}/{p_res['enviados']}",
            "veredicto": "CUMPLE" if ok else "NO CUMPLE", "evidencia": evid("PR-04_ping", p_res.get("_raw", ""))}


def _bfd(enable):
    for r, ifc in [("r-aqp", "gre2"), ("r-hq1", "gre2")]:
        n = "" if enable else "no "
        dx(r, f"vtysh -c 'conf t' -c 'interface {ifc}' -c '{n}ip ospf bfd' "
              + ("-c 'ip ospf bfd profile rapido' -c 'ipv6 ospf6 bfd profile rapido'" if enable else "-c 'no ipv6 ospf6 bfd'"))


def _wan_cut_test(router, seconds, fail_at, hold, src, label):
    w = wan(router)
    p = ping_series(src, APP, seconds)
    time.sleep(fail_at)
    t_fail = now()
    cut("isp-a", w["isp_iface"])
    time.sleep(hold)
    restore("isp-a", w["isp_iface"])
    return t_fail, outage(p)


def wait_primary(max_wait=120):
    """Espera a que Arequipa vuelva a usar el tunel principal T2 en ambos sentidos; devuelve segundos."""
    t0 = time.time()
    aqp_lan = H["pc-aqp-ops"]["ip4"]
    while time.time() - t0 < max_wait:
        a = dx("r-aqp", f"ip route get {APP}")[1]
        b = dx("r-hq1", f"ip route get {aqp_lan}")[1]
        if "gre2" in a and "gre2" in b:
            return round(time.time() - t0, 1)
        time.sleep(1)
    return None


@test("PR-05", "P2", "Falla del enlace ISP-A en Arequipa: conmutacion al tunel de respaldo (con y sin BFD)")
def pr05():
    res = {}
    if SEC:
        res["espera_inicial_s"] = wait_primary()
    t, a = _wan_cut_test("r-aqp", 20, 4, 12, "pc-aqp-ops", "bfd")
    res["con_bfd"] = a
    if SEC:
        res["retorno_a_principal_s"] = wait_primary()     # IKE + OSPF vuelven a T2 tras reparar
        _bfd(False)
        time.sleep(5)                                     # quitar BFD reinicia la adyacencia OSPF de T2:
        assert wait_primary() is not None, "T2 no volvio" # el corte solo vale si el trafico ya volvio a T2
        time.sleep(2)
        t2, b = _wan_cut_test("r-aqp", 65, 4, 55, "pc-aqp-ops", "sin_bfd")
        res["sin_bfd"] = b
        _bfd(True)
        res["retorno_a_principal_sin_bfd_s"] = wait_primary()
    else:
        time.sleep(25)
    ok = SEC and a["corte_max_s"] < 3
    txt = f"con BFD: corte {a['corte_max_s']} s" if SEC else f"sin enlace alterno: corte {a['corte_max_s']} s"
    if SEC:
        txt += (f"; sin BFD (solo OSPF dead-interval 40 s): corte {res['sin_bfd']['corte_max_s']} s; "
                f"retorno a T2 tras reparar: {res['retorno_a_principal_s']} s")
    return {"condicion": "ping cada 100 ms pc-aqp-ops -> app-guias; se descarta el trafico ISP-A -> Arequipa (netem 100 %)",
            "esperado": "conmutacion a T3 (ISP-B) en < 1-2 s con BFD" if SEC else "sin enlace alterno: corte durante toda la falla (12 s)",
            "falla": t, **res, "resultado": txt, "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-05_ping", a.get("_raw", "") + "\n\n" + res.get("sin_bfd", {}).get("_raw", ""))}


@test("PR-06", "P2", "Falla del ISP-A en la sede central (BGP + tuneles)")
def pr06():
    w = wan("r-hq1")
    p_inet = probe_series(CLIENT, 25, f"curl -sf -m1 -o /dev/null http://{INET}/")     # conexiones nuevas
    p_sess = ping_series(CLIENT, INET, 25)                                            # sesion existente (NAT)
    p_aqp = ping_series("pc-aqp-ops", APP, 25)
    p_cus = ping_series("pc-cus-ops", APP, 25)
    time.sleep(4)
    t_fail = now()
    cut("isp-a", w["isp_iface"])
    time.sleep(14)
    bgp = dx("r-hq1", "vtysh -c 'show ip route 0.0.0.0/0' -c 'show bgp ipv4 unicast summary'")[1] if SEC else ""
    restore("isp-a", w["isp_iface"])
    r_inet, r_sess = probe_outage(p_inet), outage(p_sess)
    r_aqp, r_cus = outage(p_aqp), outage(p_cus)
    time.sleep(20)
    ok = SEC and r_inet["corte_max_s"] < 5 and r_aqp["corte_max_s"] < 5
    return {"condicion": "se descarta el trafico ISP-A -> R-HQ1 durante 14 s",
            "esperado": "conexiones nuevas a Internet por ISP-B (BGP) y Arequipa por T3; Cusco sin respaldo" if SEC
            else "sede central sin Internet y todas las agencias aisladas",
            "falla": t_fail, "internet_hq": r_inet, "internet_sesion_existente": r_sess,
            "arequipa_app": r_aqp, "cusco_app": r_cus,
            "resultado": f"Internet HQ (conexiones nuevas): corte {r_inet['corte_max_s']} s | sesion ya abierta (NAT): "
                         f"{r_sess['corte_max_s']} s | Arequipa->app: {r_aqp['corte_max_s']} s | "
                         f"Cusco->app: {r_cus['corte_max_s']} s",
            "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-06_bgp", bgp + "\n\n" + r_inet.get("_raw", "") + "\n\n" + r_sess.get("_raw", ""))}


@test("PR-07", "P2", "Falla del enlace unico de Cusco (contraste)")
def pr07():
    t, a = _wan_cut_test("r-cus", 20, 4, 10, "pc-cus-ops", "cus")
    time.sleep(20)
    return {"condicion": "Cusco tiene un solo enlace (decision de costo); se corta 10 s",
            "esperado": "corte durante toda la falla (no hay respaldo)", "falla": t, "ping": a,
            "resultado": f"corte {a['corte_max_s']} s de 10 s de falla",
            "veredicto": "CONTRASTE", "evidencia": evid("PR-07_ping", a.get("_raw", ""))}


def _mttd(nombre, inject, revert, alerta, labels, max_wait=90):
    t0 = time.time()
    inject()
    det = None
    while time.time() - t0 < max_wait:
        if alert_firing(alerta, **labels):
            det = round(time.time() - t0, 1)
            break
        time.sleep(1)
    time.sleep(3)
    t1 = time.time()
    revert()
    res = None
    while time.time() - t1 < max_wait:
        if not alert_firing(alerta, **labels):
            res = round(time.time() - t1, 1)
            break
        time.sleep(1)
    return {"falla": nombre, "alerta": alerta, "mttd_s": det, "resolucion_tras_reparar_s": res,
            "mttr_total_s": round(det + 3 + res, 1) if det is not None and res is not None else None}


@test("PR-08", "P3", "Deteccion automatica de fallas: MTTD y MTTR")
def pr08():
    if not SEC:
        return {"resultado": "Sin monitoreo centralizado: la falla solo se conoce cuando el usuario llama a soporte "
                             "(deteccion manual, tiempo no acotado)", "veredicto": "NO CUMPLE"}
    cus, aqp = wan("r-cus")["isp_iface"], wan("r-aqp")["isp_iface"]
    hq1 = INV["routers"]["r-hq1"]["wan"][0]["ip"]
    casos = [
        _mttd("Caida del enlace WAN de Cusco", lambda: cut("isp-a", cus), lambda: restore("isp-a", cus),
              "SedeCaida", {"site": "cus"}),
        _mttd("Tunel IPsec T4 (Juliaca) bloqueado",
              lambda: (dx("r-jul", f"nft insert rule inet andes input ip saddr {hq1} udp dport {{500,4500}} drop; "
                                   f"nft insert rule inet andes input ip saddr {hq1} meta l4proto esp drop; "
                                   "swanctl --terminate --ike t4-r-hq1 --timeout 2 >/dev/null 2>&1; true")),
              lambda: dx("r-jul", "nft -f /etc/andes/nftables.nft"), "TunelIPsecCaido", {"conn": "t4-r-hq1"}),
        _mttd("Sesion BGP R-HQ1 <-> ISP-A caida",
              lambda: dx("r-hq1", "vtysh -c 'conf t' -c 'router bgp 65100' -c 'neighbor 198.51.100.1 shutdown'"),
              lambda: dx("r-hq1", "vtysh -c 'conf t' -c 'router bgp 65100' -c 'no neighbor 198.51.100.1 shutdown'"),
              "BGPCaido", {"router": "r-hq1"}),
        _mttd("app-guias no responde",
              lambda: subprocess.run(["docker", "pause", cname("srv-app")], capture_output=True),
              lambda: subprocess.run(["docker", "unpause", cname("srv-app")], capture_output=True),
              "AppGuiasNoDisponible", {}),
        _mttd("Latencia alta en el enlace de Arequipa (+200 ms)", lambda: cut("isp-a", aqp, "delay 200ms"),
              lambda: restore("isp-a", aqp), "LatenciaAlta", {"site": "aqp"}),
    ]
    det = [c for c in casos if c["mttd_s"] is not None]
    avg = round(sum(c["mttd_s"] for c in det) / len(det), 1) if det else None
    time.sleep(15)
    st, alog = http("GET", f"{NETOPS}/alerts?limite=40")
    return {"condicion": "5 fallas inyectadas secuencialmente; Prometheus muestrea cada 5 s",
            "esperado": "100 % de fallas detectadas con MTTD < 60 s", "casos": casos,
            "resultado": f"detectadas {len(det)}/5; MTTD promedio {avg} s",
            "mttd_promedio_s": avg, "veredicto": "CUMPLE" if len(det) == 5 and avg and avg < 60 else "NO CUMPLE",
            "evidencia": evid("PR-08_alertas_netops", json.dumps(alog, indent=1, ensure_ascii=False))}


def _matrix():
    exp = {  # (prueba, comando, {rol: permitido})
        "app_http":      (lambda s: f"nc -z -w2 {APP} 8080", {"adm": True, "ops": True, "inv": False}),
        "app_http_ipv6": (lambda s: f"nc -6 -z -w2 {APP6} 8080", {"adm": True, "ops": True, "inv": False}),
        "base_datos":    (lambda s: f"nc -z -w2 {DB} 5432", {"adm": True, "ops": False, "inv": False}),
        "internet":      (lambda s: f"curl -sf -m3 -o /dev/null http://{INET}/", {"adm": True, "ops": False, "inv": True}),
        "ssh_router":    (lambda s: f"nc -z -w2 {INV['routers'][next(r for r in INV['routers'] if INV['routers'][r]['site'] == s)]['mgmt']} 22",
                          {"adm": False, "ops": False, "inv": False}),
        "lateral_otra_sede": (lambda s: f"ping -c1 -W1 {H['pc-' + ('cd' if s != 'cd' else 'aqp') + '-adm']['ip4']}",
                              {"adm": False, "ops": False, "inv": False}),
        "lateral_misma_sede": (lambda s: f"ping -c1 -W1 {H['pc-' + s + '-adm']['ip4']}", {"ops": False, "inv": False}),
    }
    return exp


@test("PR-09", "P4", "Matriz de accesos (15 equipos x 7 pruebas)")
def pr09():
    rows, ok_n, tot = [], 0, 0
    for h, d in H.items():
        if not h.startswith("pc-"):
            continue
        for name, (cmd, allowed) in _matrix().items():
            if d["rol"] not in allowed:
                continue
            rc, _ = dx(h, cmd(d["site"]) + " >/dev/null 2>&1", 20)
            got, want = rc == 0, allowed[d["rol"]]
            ok_n += got == want
            tot += 1
            rows.append({"origen": h, "prueba": name, "esperado": "permitido" if want else "bloqueado",
                         "obtenido": "permitido" if got else "bloqueado", "cumple": got == want})
    pct = round(100 * ok_n / tot, 1)
    viol = [r for r in rows if not r["cumple"]]
    tabla = "\n".join(f"{r['origen']:12} {r['prueba']:20} esperado={r['esperado']:10} obtenido={r['obtenido']:10} "
                      f"{'OK' if r['cumple'] else 'VIOLACION'}" for r in rows)
    return {"condicion": "cada PC (ADMIN/OPERACIONES/INVITADOS de las 5 sedes) intenta 7 accesos",
            "esperado": "100 % de cumplimiento de la matriz de la ficha (seccion 7.10)",
            "resultado": f"cumplimiento {pct} % ({ok_n}/{tot}); violaciones: {len(viol)}",
            "cumplimiento_pct": pct, "casos": tot, "violaciones": viol[:40],
            "veredicto": "CUMPLE" if pct == 100 else "NO CUMPLE", "evidencia": evid("PR-09_matriz", tabla)}


@test("PR-10", "P4", "Reconocimiento con Nmap desde la red de INVITADOS")
def pr10():
    targets = [APP, DB] + [r["mgmt"] for r in INV["routers"].values()] + ([H["noc"]["ip4"]] if SEC else [])
    rc, out = dx("pc-hq-inv", "nmap -Pn -sT -T4 --open -p 22,80,3000,5432,8000,8080,9090,9100,9342 "
                              f"--max-retries 1 --host-timeout 20s -oG - {' '.join(targets)}", 300)
    abiertos = []
    for line in out.splitlines():
        m = re.match(r"Host: (\S+).*Ports: (.*)", line)
        if m:
            abiertos += [f"{m.group(1)}:{p.split('/')[0]}" for p in m.group(2).split(", ") if "/open/" in p]
    return {"condicion": f"nmap TCP desde pc-hq-inv contra {len(targets)} equipos de infraestructura",
            "esperado": "0 servicios internos visibles para invitados" if SEC else "servicios expuestos (linea base)",
            "resultado": f"{len(abiertos)} servicios abiertos visibles: {abiertos}", "servicios_visibles": abiertos,
            "veredicto": "CUMPLE" if not abiertos else "NO CUMPLE", "evidencia": evid("PR-10_nmap", out)}


@test("PR-11", "Base", "Conectividad IPv4/IPv6 entre routers y agregacion de rutas")
def pr11():
    rs = INV["routers"]
    ok4 = ok6 = tot = 0
    for a in rs:
        for b in rs:
            if a == b:
                continue
            tot += 1
            ok4 += dx(a, f"ping -c1 -W1 -I {rs[a]['mgmt']} {rs[b]['mgmt']} >/dev/null")[0] == 0
            ida, idb = rs[a]["mgmt"].split(".")[-1], rs[b]["mgmt"].split(".")[-1]
            ok6 += dx(a, f"ping -6 -c1 -W1 -I fd00:acd:0:ffff::{ida} fd00:acd:0:ffff::{idb} >/dev/null")[0] == 0
    _, rt = dx("r-cd", "vtysh -c 'show ip route ospf' -c 'show ipv6 route ospf6'")
    summ = {p: p in rt for p in ["10.10.32.0/19", "10.10.64.0/19", "fd00:acd:0:1000::/52", "fd00:acd:0:2000::/52"]}
    no_spec = "10.10.33.0/24" not in rt and "10.10.65.0/24" not in rt
    _, ospf = dx("r-hq1", "vtysh -c 'show ip ospf neighbor' -c 'show ipv6 ospf6 neighbor' -c 'show bgp summary'")
    ok = ok4 == tot and ok6 == tot and (not SEC or (all(summ.values()) and no_spec))
    return {"condicion": "malla completa de pings entre loopbacks; tabla de rutas de R-CD (Area 0)",
            "esperado": "100 % de alcance v4/v6; el Area 0 recibe solo los resumenes /19 y /52",
            "resultado": f"IPv4 {ok4}/{tot}, IPv6 {ok6}/{tot}; resumenes en R-CD: {summ}; especificas ocultas: {no_spec}",
            "veredicto": "CUMPLE" if ok else ("PARCIAL" if ok4 == tot else "NO CUMPLE"),
            "evidencia": evid("PR-11_rutas", rt + "\n\n" + ospf)}


@test("PR-12", "Base", "Calidad de transmision con WAN degradada (netem 80 +/- 20 ms, 1 % perdida)")
def pr12():
    w = wan("r-aqp")
    dst = H["pc-aqp-adm"]["ip4"]
    dx("pc-aqp-adm", "pkill iperf3; iperf3 -s -D")

    def medir():
        _, pg = dx(CLIENT, f"ping -c 50 -i 0.2 -W 2 {dst}", 60)
        m = re.search(r"(\d+)% packet loss.*?= [\d.]+/([\d.]+)/[\d.]+/([\d.]+)", pg, re.S)
        _, u = dx(CLIENT, f"iperf3 -c {dst} -u -b 10M -t 8 -J", 60)
        try:
            s = json.loads(u)["end"]["sum"]
            uj, ul = round(s["jitter_ms"], 2), round(s["lost_percent"], 2)
        except Exception:  # noqa
            uj = ul = None
        return {"rtt_ms": float(m.group(2)) if m else None, "rtt_mdev_ms": float(m.group(3)) if m else None,
                "ping_perdida_pct": float(m.group(1)) if m else None, "udp_jitter_ms": uj, "udp_perdida_pct": ul}
    normal = medir()
    # limit 10000: la cola por defecto de netem (1000 paq.) descartaria trafico por si misma
    cut("isp-a", w["isp_iface"], "delay 80ms 20ms distribution normal loss 1% limit 10000")
    degradada = medir()
    restore("isp-a", w["isp_iface"])
    dx("pc-aqp-adm", "pkill iperf3")
    return {"condicion": f"{CLIENT} -> pc-aqp-adm; netem en ISP-A hacia Arequipa",
            "esperado": "medicion de referencia (RTT, jitter, perdida)", "normal": normal, "degradada": degradada,
            "resultado": f"normal RTT {normal['rtt_ms']} ms / jitter {normal['udp_jitter_ms']} ms; degradada RTT "
                         f"{degradada['rtt_ms']} ms (mdev {degradada['rtt_mdev_ms']}) / jitter {degradada['udp_jitter_ms']} ms"
                         f" / perdida {degradada['udp_perdida_pct']} %",
            "veredicto": "MEDIDO"}


@test("PR-13", "Automatizacion", "netops-api: consultas y drenado de un tunel sin corte")
def pr13():
    if not SEC:
        return {"resultado": "La linea base no dispone de API de automatizacion", "veredicto": "NO APLICA"}
    calls = {}
    for path in ["/status", "/routers", "/routers/r-aqp/ospf", "/routers/r-hq1/bgp", "/tunnels"]:
        calls["GET " + path] = http("GET", NETOPS + path)[0]
    p = ping_series("pc-aqp-ops", APP, 14)
    time.sleep(3)
    calls["POST drain r-aqp gre2"] = http("POST", f"{NETOPS}/routers/r-aqp/drain?tunel=gre2")[0]
    calls["POST drain r-hq1 gre2"] = http("POST", f"{NETOPS}/routers/r-hq1/drain?tunel=gre2")[0]
    time.sleep(4)
    _, via = dx("r-aqp", f"vtysh -c 'show ip route {APP}'")
    calls["POST undrain r-aqp gre2"] = http("POST", f"{NETOPS}/routers/r-aqp/undrain?tunel=gre2")[0]
    calls["POST undrain r-hq1 gre2"] = http("POST", f"{NETOPS}/routers/r-hq1/undrain?tunel=gre2")[0]
    r = outage(p)
    retorno = wait_primary(30)                     # undrain efectivo: ambos sentidos de vuelta en T2
    # drenado de UN solo extremo: el retorno llega por el otro hub; la API debe poder deshacerlo
    calls["POST drain solo r-aqp gre2"] = http("POST", f"{NETOPS}/routers/r-aqp/drain?tunel=gre2")[0]
    time.sleep(4)
    calls["POST undrain solo r-aqp gre2"] = http("POST", f"{NETOPS}/routers/r-aqp/undrain?tunel=gre2")[0]
    retorno_1 = wait_primary(30)
    calls["POST /backup"] = http("POST", NETOPS + "/backup", 60)[0]
    por_t3 = "gre3" in via
    ok = (all(c == 200 for c in calls.values()) and por_t3 and r["perdidos"] <= 2
          and retorno is not None and retorno_1 is not None)
    return {"condicion": "trafico continuo Arequipa -> app mientras la API drena el tunel principal T2",
            "esperado": "HTTP 200 en todas las llamadas; el trafico pasa a T3 sin perdida",
            "llamadas": calls, "ruta_durante_drain": via, "ping": r,
            "retorno_a_T2_s": retorno, "retorno_a_T2_drain_un_extremo_s": retorno_1,
            "resultado": f"HTTP {sorted(set(calls.values()))}; ruta por T3 (gre3): {por_t3}; perdidos {r['perdidos']}; "
                         f"vuelta a T2 tras undrain: {retorno} s (un extremo: {retorno_1} s)",
            "veredicto": "CUMPLE" if ok else "NO CUMPLE", "evidencia": evid("PR-13_drain", via + "\n\n" + r.get("_raw", ""))}


# ----------------------------------------------------------------------------- v2
@test("PR-14", "QoS", "app-guias con la WAN de Arequipa saturada por invitados (sin y con QoS)")
def pr14():
    dx("inet", "pkill iperf3; iperf3 -s -D")
    res, raw = {}, ""
    try:
        for modo in ("off", "on"):
            dx("r-aqp", f"bash /etc/andes/qos.sh {modo}")
            time.sleep(1)
            reposo = lat_stats(lat_series("pc-aqp-ops", 5))
            carga = dx_bg("pc-aqp-inv", f"iperf3 -c {INET} -t 17 -P 8 -J")
            time.sleep(3)                               # deja que TCP llene el enlace
            p, q = lat_series("pc-aqp-ops", 12), ping_series("pc-aqp-ops", APP, 12)
            lat, pg = lat_stats(p), outage(q)
            rtts = [float(x) for x in re.findall(r"time=([\d.]+)", pg["_raw"])]
            jitter = round(sum(abs(b - a) for a, b in zip(rtts, rtts[1:])) / max(1, len(rtts) - 1), 2)
            try:
                inv = round(json.loads(carga.communicate()[0])["end"]["sum_received"]["bits_per_second"] / 1e6, 1)
            except Exception:  # noqa
                inv = None
            _, colas = dx("r-aqp", "tc -s class show dev eth1; tc -s qdisc show dev eth1")
            res["con_qos" if modo == "on" else "sin_qos"] = {
                "reposo": reposo, "saturado": lat, "ping_perdida_pct": pg["perdida_pct"], "jitter_ms": jitter, "invitados_mbps": inv}
            raw += f"##### QoS {modo}\n{colas}\n\n{lat['_raw']}\n{pg['_raw']}\n"
    finally:
        dx("r-aqp", "bash /etc/andes/qos.sh on")
        dx("inet", "pkill iperf3")
    s, c = res["sin_qos"], res["con_qos"]
    ok = (s["invitados_mbps"] or 0) > 30 and (c["invitados_mbps"] or 0) > 30 and c["saturado"]["fallidos"] == 0 \
        and c["ping_perdida_pct"] == 0 and c["saturado"]["p95_ms"] < s["saturado"]["p95_ms"] / 3
    f = lambda x: (f"mediana {x['saturado']['p50_ms']} / p95 {x['saturado']['p95_ms']} ms (en reposo {x['reposo']['p95_ms']}), jitter {x['jitter_ms']} ms, "
                   f"perdida {x['ping_perdida_pct']} %, invitados {x['invitados_mbps']} Mbps")
    return {"condicion": "pc-aqp-inv sube datos a Internet con 8 flujos TCP; pc-aqp-ops usa app-guias. Mismo limite de 50 Mbps en ambos casos",
            "esperado": "con QoS: p95 al menos 3 veces menor, sin perdida, y los invitados conservan > 30 Mbps", **res,
            "resultado": f"SIN QoS: {f(s)} | CON QoS: {f(c)}", "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-14_qos", raw)}


@test("PR-15", "EtherChannel", "Corte de un cable del EtherChannel entre los switches de Lima")
def pr15():
    ver = "grep -E 'Number of ports|Slave Interface|MII Status' /proc/net/bonding/po1"
    casos = {"inicio": dx("sw-hq", ver)[1]}

    def espera_lacp():
        for _ in range(40):
            if "Number of ports: 2" in dx("sw-hq", ver)[1] and "Number of ports: 2" in dx("sw-hq2", ver)[1]:
                return True
            time.sleep(0.5)
        return False

    def caso(nombre, romper, reparar, seg=8, falla=5):
        p = ping_series("pc-hq-ops", APP, seg)
        time.sleep(2)
        romper()
        time.sleep(falla)
        estado = dx("sw-hq", ver)[1]
        reparar()
        r = outage(p)
        r["lacp_recuperado"] = espera_lacp()
        r["puertos_durante_falla"] = estado
        return r

    link = lambda ifs, s: (lambda: dx("sw-hq", "; ".join(f"ip link set {i} {s}" for i in ifs)))

    def mudo(p1, p2, on):                           # cable con enlace "arriba" que no pasa tramas
        a = "add" if on else "del"
        dx("sw-hq", f"tc qdisc {a} dev {p1} root netem{' loss 100%' if on else ''}")
        dx("sw-hq2", f"tc qdisc {a} dev {p2} root netem{' loss 100%' if on else ''}")
    casos["cable_1"] = caso("cable 1", link(["eth3"], "down"), link(["eth3"], "up"))
    casos["cable_2"] = caso("cable 2", link(["eth4"], "down"), link(["eth4"], "up"))
    # el ping usa uno solo de los cables (segun el hash): se prueban los dos para acertar con el que esta en uso
    casos["cable_1_mudo"] = caso("cable 1 mudo", lambda: mudo("eth3", "eth1", True), lambda: mudo("eth3", "eth1", False), 12, 8)
    casos["cable_2_mudo"] = caso("cable 2 mudo", lambda: mudo("eth4", "eth2", True), lambda: mudo("eth4", "eth2", False), 12, 8)
    casos["ambos"] = caso("ambos", link(["eth3", "eth4"], "down"), link(["eth3", "eth4"], "up"), 10, 5)
    a, b, m1, m2, z = (casos[k] for k in ("cable_1", "cable_2", "cable_1_mudo", "cable_2_mudo", "ambos"))
    m = max(m1, m2, key=lambda x: x["corte_max_s"])
    ok = max(a["corte_max_s"], b["corte_max_s"]) < 1 and m["corte_max_s"] < 5 and z["corte_max_s"] >= 4 \
        and all(x["lacp_recuperado"] for x in (a, b, m1, m2, z))
    return {"condicion": "ping cada 100 ms pc-hq-ops -> app-guias, que cruza po1 (sw-hq2 <-> sw-hq)",
            "esperado": "un cable cortado: < 1 s; cable que falla sin apagarse: < 5 s (LACP); ambos cortados: sin servicio", **casos,
            "resultado": f"corte cable 1: {a['corte_max_s']} s | cable 2: {b['corte_max_s']} s | falla en silencio (peor de los dos): "
                         f"{m['corte_max_s']} s | ambos (contraste): {z['corte_max_s']} s",
            "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-15_etherchannel", "\n\n".join(f"##### {k}\n{v['puertos_durante_falla']}\n{v['_raw']}"
                                                                 for k, v in casos.items() if isinstance(v, dict)))}


@test("PR-16", "SD-WAN", "ISP-A lento hacia Arequipa, sin caerse (sin y con SD-WAN)")
def pr16():
    w, res, raw = wan("r-aqp"), {}, ""

    def enlace_sano():                                  # la medicion anterior no debe contaminar la siguiente
        for _ in range(60):
            m = http("GET", f"{SDWAN}/sdwan")[1]["sedes"]["r-aqp"]["medidas"].get("gre2", {})
            if m.get("cumple_sla") and m["perdida_pct"] == 0 and m["rtt_ms"] < 5:
                return True
            time.sleep(0.5)
        return False
    ruta = lambda: "gre3" if "gre3" in dx("r-aqp", f"ip route get {APP}")[1] else "gre2"
    try:
        for modo in ("sin_sdwan", "con_sdwan"):
            assert enlace_sano(), "el tunel principal no se recupero"
            sdwan_modo(modo == "con_sdwan")
            assert wait_primary(30) is not None, "la red no esta en el tunel principal"
            p = lat_series("pc-aqp-ops", 24, 0.2)
            time.sleep(3)
            t0 = time.time()
            cut("isp-a", w["isp_iface"], "delay 150ms 10ms loss 3% limit 10000")
            desvio = None
            while time.time() - t0 < 20:
                if desvio is None and ruta() == "gre3":
                    desvio = round(time.time() - t0, 1)
                time.sleep(0.3)
            _, bfd = dx("r-aqp", "vtysh -c 'show bfd peers brief'")
            lat = lat_stats(p, t0 + 12)                 # regimen estable: 12 s despues de degradar
            restore("isp-a", w["isp_iface"])
            res[modo] = {"desvio_s": desvio, "app_estable": lat}
            raw += f"##### {modo}\n{bfd}\n{lat['_raw']}\n"
        t1, vuelta = time.time(), None
        while time.time() - t1 < 40:
            if ruta() == "gre2":
                vuelta = round(time.time() - t1, 1)
                break
            time.sleep(0.3)
        res["retorno_s"] = vuelta
    finally:
        restore("isp-a", w["isp_iface"])
        sdwan_modo(True)
    _, evs = http("GET", f"{SDWAN}/sdwan/eventos")
    s, c = res["sin_sdwan"], res["con_sdwan"]
    ok = s["desvio_s"] is None and c["desvio_s"] is not None and c["desvio_s"] < 15 \
        and c["app_estable"]["p95_ms"] < 100 and res["retorno_s"] is not None
    return {"condicion": "ISP-A -> Arequipa con +150 ms (+/- 10) y 3 % de perdida: el enlace sigue arriba",
            "esperado": "sin SD-WAN: BFD no lo ve como falla y app sigue lenta; con SD-WAN: desvio a T3 (ISP-B) en < 15 s y retorno",
            **res, "resultado": f"SIN SD-WAN: desvio {s['desvio_s'] or 'no'}, app mediana {s['app_estable']['p50_ms']} / p95 {s['app_estable']['p95_ms']} ms | CON SD-WAN: "
                                f"desvio en {c['desvio_s']} s, app mediana {c['app_estable']['p50_ms']} / p95 {c['app_estable']['p95_ms']} ms, retorno {res['retorno_s']} s tras reparar",
            "veredicto": "CUMPLE" if ok else "NO CUMPLE",
            "evidencia": evid("PR-16_sdwan", raw + "\n" + json.dumps(evs, indent=1, ensure_ascii=False))}


# ----------------------------------------------------------------------------- main
ALL = [pr11, pr01, pr02, pr03, pr09, pr10, pr12, pr04, pr05, pr06, pr07, pr13, pr08, pr14, pr15, pr16]


def main():
    print(f"Perfil: {PROFILE}  ->  {OUT}")
    for fn in ALL:
        if not ONLY or fn.meta[0] in ONLY:
            record(fn)
    (OUT / "resultados.json").write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False), encoding="utf-8")
    md = [f"# Resultados de pruebas - perfil `{PROFILE}`", "", f"Ejecucion: {now()}", "",
          "| ID | Problema | Prueba | Resultado medido | Veredicto |", "|---|---|---|---|---|"]
    for r in sorted(RESULTS, key=lambda x: x["id"]):
        md.append(f"| {r['id']} | {r['problema']} | {r['titulo']} | {r.get('resultado', '').replace('|', '/')} | "
                  f"**{r.get('veredicto')}** |")
    (OUT / "resumen.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nResultados: {OUT / 'resumen.md'}")


if __name__ == "__main__":
    main()
