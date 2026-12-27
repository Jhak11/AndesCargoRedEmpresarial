#!/usr/bin/env python3
"""
ANDES CARGO S.A.C. - Generador de la red como codigo (v2: + EtherChannel, QoS y SD-WAN).

A partir de un unico inventario (este archivo) genera:
  topologies/<perfil>.clab.yml           topologia Containerlab
  configs/<perfil>/<nodo>/...            net.sh, frr.conf, swanctl.conf, nftables.nft, keepalived.conf, dnsmasq.conf
  configs/<perfil>/inventory.json        inventario para pruebas y netops-api
  monitoring/prometheus/*.yml            (solo perfil andes) targets y reglas de alerta

Perfiles:
  andes     solucion v1 + EtherChannel (LACP), QoS (DSCP + HTB/fq_codel) y SD-WAN (ruta segun SLA)
            La linea base sigue en el proyecto original (ProyectoRedDocker).

Uso:  python scripts/generate.py            
"""
import ipaddress as ip
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Nombre, subred y puertos propios: no choca con el laboratorio original (clab-andes-*).
LAB_NAME = "andes2"
MGMT_ID = 50
PORTS = ["3001:3000", "9091:9090", "9094:9093", "8010:8000", "8011:8001"]
# QoS: capacidad contratada de cada enlace WAN (Mbit/s) y clases (DSCP en la cabecera exterior)
WAN_MBIT = {"hq": 100, "agencia": 50}
#          id   nombre      % garantizado  % maximo  prioridad
QOS = [(10, "control",   10,  30, 0),      # CS6: OSPF, BFD, BGP + IKE
       (20, "app-guias", 40,  95, 1),      # AF31
       (30, "resto",     40, 100, 2),      # sin marca
       (40, "invitados", 10, 100, 3)]      # CS1
# Usuario/organizacion de Docker Hub. Local: "andes". Para usar las imagenes publicadas:
#   ANDES_DOCKER_USER=<usuario> python scripts/generate.py
DOCKER_USER = os.getenv("ANDES_DOCKER_USER", "andes")
IMG = {
    "router": f"{DOCKER_USER}/andes-router:v1",
    "host": f"{DOCKER_USER}/andes-host:v1",
    "app": f"{DOCKER_USER}/andes-app:v1",
    "netops": f"{DOCKER_USER}/andes-netops:v1",
}

# --------------------------------------------------------------------------- inventario
SITES = {
    #        nombre                              bloque /20   id IPv6  area OSPF
    "hq":  {"name": "Lima - Sede central (HQ)",           "base": 0,  "ss": 0x01, "area": 0},
    "cd":  {"name": "Callao - Centro de distribucion",    "base": 16, "ss": 0x02, "area": 0},
    "aqp": {"name": "Arequipa - Agencia",                 "base": 32, "ss": 0x11, "area": 10},
    "jul": {"name": "Juliaca - Agencia",                  "base": 64, "ss": 0x21, "area": 20},
    "cus": {"name": "Cusco - Agencia",                    "base": 80, "ss": 0x22, "area": 20},
}
VLANS = {10: ("ADMIN", 1), 20: ("OPERACIONES", 2), 30: ("INVITADOS", 3), 50: ("SERVIDORES", 5), 99: ("GESTION", 9)}
AREA_RANGES = {10: ("10.10.32.0/19", "fd00:acd:0:1000::/52"), 20: ("10.10.64.0/19", "fd00:acd:0:2000::/52")}

ISPS = {
    "isp-a": {"asn": 64501, "block": "198.51.100.0/24", "rid": "192.0.2.1"},
    "isp-b": {"asn": 64502, "block": "203.0.113.0/24", "rid": "192.0.2.2"},
}
ANDES_ASN = 65100
ANDES_PUBLIC = "192.0.2.128/27"
ISP_PEERING = ("192.0.2.1", "192.0.2.2")         # isp-a <-> isp-b, /30
INET_NET = "192.0.2.16/28"                       # "Internet" simulada detras de isp-a

# wan: lista de (isp, indice de /30 dentro del bloque del ISP)
ROUTERS = {
    "r-hq1": {"site": "hq",  "id": 1, "wan": [("isp-a", 0)], "lan_host": 2, "pub": "192.0.2.129", "prio": 150},
    "r-hq2": {"site": "hq",  "id": 2, "wan": [("isp-b", 0)], "lan_host": 3, "pub": "192.0.2.130", "prio": 100},
    "r-cd":  {"site": "cd",  "id": 3, "wan": [("isp-a", 1)], "lan_host": 1},
    "r-aqp": {"site": "aqp", "id": 4, "wan": [("isp-a", 2), ("isp-b", 1)], "lan_host": 1},
    "r-jul": {"site": "jul", "id": 5, "wan": [("isp-a", 3), ("isp-b", 2)], "lan_host": 1},
    "r-cus": {"site": "cus", "id": 6, "wan": [("isp-a", 4)], "lan_host": 1},
}
#          id  hub      spoke    isp      costo
TUNNELS = [(1, "r-hq1", "r-cd",  "isp-a", 10),
           (2, "r-hq1", "r-aqp", "isp-a", 10),
           (3, "r-hq2", "r-aqp", "isp-b", 100),
           (4, "r-hq1", "r-jul", "isp-a", 10),
           (5, "r-hq2", "r-jul", "isp-b", 100),
           (6, "r-hq1", "r-cus", "isp-a", 10)]
HQ_INTERLINK = "10.255.1.0/29"     # /31 por area: .0 (area 0), .2 (area 10), .4 (area 20)

APP4, DB4, NOC4 = "10.10.5.10", "10.10.5.20", "10.10.9.20"
APP6, DB6, NOC6 = "fd00:acd:0:150::10", "fd00:acd:0:150::20", "fd00:acd:0:199::20"


def v4net(site, vid):
    return ip.ip_network(f"10.10.{SITES[site]['base'] + VLANS[vid][1]}.0/24")


def v6net(site, vid):
    sid = (SITES[site]["ss"] << 8) | int(f"{vid:02d}", 16)          # SSVV
    return ip.ip_network(f"fd00:acd:0:{sid:x}::/64")


def host4(net, n):
    return str(ip.ip_network(net)[n])


def host6(net, n):
    return str(ip.ip_network(net)[n])


def site_vlans(site):
    return [10, 20, 30, 50, 99] if site == "hq" else [10, 20, 30, 99]


def wan_net(isp, idx):
    return list(ip.ip_network(ISPS[isp]["block"]).subnets(new_prefix=30))[idx]


def wan_ip(router, isp):
    for i, idx in ROUTERS[router]["wan"]:
        if i == isp:
            n = wan_net(isp, idx)
            return str(n[2]), str(n[1]), n          # (cliente, gateway ISP, red)
    raise KeyError(router + isp)


def tun_net(tid):
    return list(ip.ip_network("10.255.0.0/24").subnets(new_prefix=31))[tid - 1]


# --------------------------------------------------------------------------- topologia
class Lab:
    def __init__(self, name):
        self.name = name
        self.nodes = {}
        self.links = []
        self.ifc = {}
        self.files = {}          # ruta relativa -> contenido

    def node(self, name, **kw):
        self.nodes[name] = kw
        self.ifc[name] = 0

    def link(self, a, b):
        self.ifc[a] += 1
        self.ifc[b] += 1
        ia, ib = f"eth{self.ifc[a]}", f"eth{self.ifc[b]}"
        self.links.append((f"{a}:{ia}", f"{b}:{ib}"))
        return ia, ib

    def file(self, rel, content):
        self.files[rel] = content.rstrip() + "\n"


def build(profile):
    sec = profile == "andes"
    lab = Lab(profile)
    cfg = f"configs/{profile}"
    routers = ROUTERS if sec else {k: v for k, v in ROUTERS.items() if k != "r-hq2"}
    isps = ISPS if sec else {"isp-a": ISPS["isp-a"]}
    tunnels = TUNNELS if sec else [t for t in TUNNELS if t[3] == "isp-a"]
    R = {r: {"wan": [], "lan": None, "tunnels": [], "peer": []} for r in routers}

    # ---- nodos de proveedor e Internet
    for i in isps:
        lab.node(i, kind="router", binds=[f"../{cfg}/{i}:/etc/andes"])
    lab.node("inet", kind="host")

    # ---- enlaces WAN (orden fijo => nombres de interfaz deterministas)
    isp_ifaces = {i: [] for i in isps}
    for r, d in routers.items():
        lab.node(r, kind="router", binds=[f"../{cfg}/{r}:/etc/andes"])
    for r, d in routers.items():
        for isp, idx in d["wan"]:
            if isp not in isps:
                continue
            ir, ii = lab.link(r, isp)
            cl, gw, net = wan_ip(r, isp)
            R[r]["wan"].append({"isp": isp, "iface": ir, "ip": cl, "gw": gw, "plen": net.prefixlen, "isp_iface": ii})
            isp_ifaces[isp].append({"iface": ii, "ip": gw, "plen": net.prefixlen, "peer": r, "peer_ip": cl})
    if sec:
        ia, ib = lab.link("isp-a", "isp-b")
        isp_ifaces["isp-a"].append({"iface": ia, "ip": ISP_PEERING[0], "plen": 30, "peer": "isp-b", "peer_ip": ISP_PEERING[1]})
        isp_ifaces["isp-b"].append({"iface": ib, "ip": ISP_PEERING[1], "plen": 30, "peer": "isp-a", "peer_ip": ISP_PEERING[0]})
    ia, _ = lab.link("isp-a", "inet")
    isp_ifaces["isp-a"].append({"iface": ia, "ip": host4(INET_NET, 1), "plen": 28, "peer": "inet", "peer_ip": host4(INET_NET, 2)})
    lab.nodes["inet"]["exec"] = host_exec(host4(INET_NET, 2) + "/28", host4(INET_NET, 1)) + [
        "ash -c 'mkdir -p /srv && echo Internet-publica-simulada > /srv/index.html && cd /srv && nohup python3 -m http.server 80 >/dev/null 2>&1 &'"]

    # ---- switches y LAN
    hosts = {}
    for site in SITES:
        sw = f"sw-{site}"
        lab.node(sw, kind="host")
        trunk_ports = []
        for r in [x for x in routers if routers[x]["site"] == site]:
            ir, isw = lab.link(r, sw)
            R[r]["lan"] = ir
            trunk_ports.append(isw)
        if site == "hq" and sec:
            a, b = lab.link("r-hq1", "r-hq2")
            # Un enlace fisico con una subinterfaz 802.1Q por area (0 nativa, 10 -> VLAN 110, 20 -> VLAN 120).
            # Asi cada ABR tiene un camino INTRA-area hacia el otro en las areas 10 y 20; sin esto OSPF
            # prefiere la ruta intra-area por el tunel de respaldo (costo 100) frente a la inter-area via HQ1.
            for k, (area, vid) in enumerate([(0, None), (10, 110), (20, 120)]):
                net = list(ip.ip_network(HQ_INTERLINK).subnets(new_prefix=31))[k]
                for rr, ifc, n in [("r-hq1", a, 0), ("r-hq2", b, 1)]:
                    R[rr]["peer"].append({"iface": ifc if vid is None else f"{ifc}.{vid}", "parent": ifc,
                                          "vid": vid, "ip": str(net[n]), "area": area})
        # EtherChannel (LACP): en Lima los PC cuelgan de un switch de acceso aparte, unido por 2 cables
        bond, sw_pc, up_pc, access_pc = [], sw, [], None
        if site == "hq" and sec:
            sw_pc, access_pc = "sw-hq2", []
            lab.node(sw_pc, kind="host")
            for _ in range(2):
                a, b = lab.link(sw, sw_pc)
                bond.append(a)
                up_pc.append(b)
        access = []
        # equipos finales de usuario
        for vid, rol in [(10, "adm"), (20, "ops"), (30, "inv")]:
            h = f"pc-{site}-{rol}"
            lab.node(h, kind="host")
            p, _ = lab.link(sw_pc, h)         # puerto del lado del switch
            (access if access_pc is None else access_pc).append((p, vid))
            hosts[h] = {"site": site, "vlan": vid, "rol": rol}
        if site == "hq":
            for h, vid in [("srv-app", 50), ("srv-db", 50)] + ([("noc", 99)] if sec else []):
                lab.node(h, kind="app" if h == "srv-app" else "host")
                p, _ = lab.link(sw, h)
                access.append((p, vid))
                hosts[h] = {"site": site, "vlan": vid, "rol": h}
        lab.nodes[sw]["exec"] = switch_exec(site, trunk_ports, access, sec, bond)
        if access_pc is not None:
            lab.nodes[sw_pc]["exec"] = switch_exec(site, [], access_pc, sec, up_pc, mgmt=6)

    # direccionamiento de hosts
    flat_n = {"adm": 11, "ops": 12, "inv": 13, "srv-app": 50, "srv-db": 51}
    for h, d in hosts.items():
        site, vid = d["site"], d["vlan"]
        if sec:
            net4, net6 = v4net(site, vid), v6net(site, vid)
            n = {"srv-app": 10, "srv-db": 20, "noc": 20}.get(h, 10)
            gw = host4(net4, 1)
        else:                                            # red plana: todo en la "VLAN 1" (= bloque ADMIN)
            net4, net6 = v4net(site, 10), v6net(site, 10)
            n = flat_n[d["rol"]]
            gw = host4(net4, 1)
        ip6 = {"srv-app": APP6, "srv-db": DB6, "noc": NOC6}.get(h) if sec else None
        d.update(ip4=host4(net4, n), ip6=ip6 or host6(net6, n), gw4=gw, net4=str(net4), net6=str(net6))
        static6 = h in ("srv-app", "srv-db", "noc")
        dhcp6 = sec and h == "pc-hq-adm"
        lab.nodes[h]["exec"] = host_exec(f"{d['ip4']}/24", gw, f"{d['ip6']}/64" if static6 else None, dhcp6)

    # ---- tuneles GRE (+IPsec en perfil andes)
    for tid, hub, spoke, isp, cost in tunnels:
        net = tun_net(tid)
        area = SITES[routers[spoke]["site"]]["area"] if sec else 0
        h_ip, _, _ = wan_ip(hub, isp)
        s_ip, _, _ = wan_ip(spoke, isp)
        base = {"id": tid, "name": f"gre{tid}", "cost": cost, "area": area, "isp": isp}
        R[hub]["tunnels"].append({**base, "ip": str(net[0]), "local": h_ip, "remote": s_ip, "peer": spoke})
        R[spoke]["tunnels"].append({**base, "ip": str(net[1]), "local": s_ip, "remote": h_ip, "peer": hub})

    # ---- servicios
    lab.nodes["srv-db"]["sidecars"] = ["db"]
    lab.nodes["db"] = {"kind": "postgres"}
    if sec:
        for s in ["prometheus", "alertmanager", "blackbox", "grafana", "netops", "sdwan"]:
            lab.nodes[s] = {"kind": s}

    # ---- archivos por router
    for r in routers:
        lab.file(f"{cfg}/{r}/net.sh", router_net(r, R[r], sec))
        lab.file(f"{cfg}/{r}/frr.conf", router_frr(r, R[r], sec, routers))
        lab.file(f"{cfg}/{r}/nftables.nft", router_nft(r, R[r], sec))
        if sec:
            lab.file(f"{cfg}/{r}/qos.sh", router_qos(r, R[r]))
            lab.file(f"{cfg}/{r}/swanctl.conf", router_swanctl(r, R[r]))
            if routers[r]["site"] == "hq":
                lab.file(f"{cfg}/{r}/keepalived.conf", router_keepalived(r, R[r]))
                lab.file(f"{cfg}/{r}/dnsmasq.conf", router_dnsmasq(r, R[r]))
        key = ROOT / "configs" / "andes" / "_ssh" / "id_ed25519.pub"
        if sec and key.exists():
            lab.file(f"{cfg}/{r}/authorized_keys", key.read_text())
    for i in isps:
        lab.file(f"{cfg}/{i}/frr.conf", isp_frr(i, isp_ifaces[i], sec))

    # ---- inventario (pruebas / netops-api)
    inv = {
        "profile": profile,
        "routers": {r: {"site": routers[r]["site"], "mgmt": f"10.255.255.{routers[r]['id']}",
                        "wan": R[r]["wan"], "lan_iface": R[r]["lan"],
                        "tunnels": {t["name"]: t["cost"] for t in R[r]["tunnels"]},
                        "tunnel_detail": R[r]["tunnels"]} for r in routers},
        "hosts": hosts,
        "services": {"app": hosts["srv-app"]["ip4"], "app6": hosts["srv-app"]["ip6"],
                     "db": hosts["srv-db"]["ip4"], "inet": host4(INET_NET, 2)},
        "sites": {s: {"name": SITES[s]["name"], "area": SITES[s]["area"],
                      "vlans": {v: {"name": VLANS[v][0], "v4": str(v4net(s, v)), "v6": str(v6net(s, v))}
                                for v in site_vlans(s)} if sec else {1: {"name": "PLANA", "v4": str(v4net(s, 10))}}}
                  for s in SITES},
    }
    lab.file(f"{cfg}/inventory.json", json.dumps(inv, indent=2, ensure_ascii=False))
    lab.file(f"topologies/{LAB_NAME}.clab.yml", clab_yaml(lab, profile))
    if sec:
        lab.file("monitoring/prometheus/prometheus.yml", prometheus_yml(inv))
        lab.file("monitoring/grafana/dashboards/andes-noc.json",
                 json.dumps(grafana_dashboard(), indent=1, ensure_ascii=False))
    return lab


# --------------------------------------------------------------------------- hosts y switches
def host_exec(ip4, gw4, ip6=None, dhcp6=False):
    cmds = ["ip route del default dev eth0", "ip -6 route del default dev eth0",
            "sh -c 'echo 0 > /proc/sys/net/ipv6/conf/eth0/accept_ra'",
            f"ip addr add {ip4} dev eth1", f"ip route replace default via {gw4} dev eth1",
            "sh -c 'echo 1 > /proc/sys/net/ipv6/conf/eth1/accept_ra'"]
    # Containerlab crea los enlaces con MTU 9500. Con MTU 1500 y sin super-paquetes GSO las colas QoS
    # ven tramas de tamano real; con 9500 la cola FIFO guardaba 6 veces mas datos y exageraba el retardo.
    cmds.append("ip link set dev eth1 mtu 1500 gso_max_segs 1")
    if ip6:
        cmds.append(f"ip -6 addr add {ip6} dev eth1")
    if dhcp6:
        cmds.append("ash -c 'dhcpcd -6 -b -q eth1 >/dev/null 2>&1'")
    return cmds


def switch_exec(site, trunks, access, sec, bond=(), mgmt=5):
    """Switch de acceso: Linux bridge con vlan_filtering (802.1Q)."""
    c = ["ip route del default dev eth0", "ip -6 route del default dev eth0",
         "ip link add br0 type bridge vlan_filtering %d vlan_default_pvid %d" % ((1, 0) if sec else (0, 1)),
         "ip link set br0 up"]
    vl = " ".join(str(v) for v in site_vlans(site))
    if bond:    # EtherChannel: LACP (802.3ad) con temporizador rapido (deteccion en 3 s si el cable falla "en silencio")
        c.append("ip link add po1 type bond mode 802.3ad miimon 100 lacp_rate fast xmit_hash_policy layer2+3")
        for p in bond:
            c += [f"ip link set {p} down", f"ip link set {p} master po1", f"ip link set {p} up"]
        trunks = list(trunks) + ["po1"]
    for p in trunks:
        c += [f"ip link set {p} master br0", f"ip link set {p} up"]
        if sec:
            c.append(f"ash -c 'for v in {vl}; do bridge vlan add dev {p} vid $v; done'")
    for p, vid in access:
        c += [f"ip link set {p} master br0", f"ip link set {p} up"]
        if sec:
            c.append(f"bridge vlan add dev {p} vid {vid} pvid untagged")
    if sec:     # IP de gestion del switch en la VLAN 99
        n99 = v4net(site, 99)
        c += ["bridge vlan add dev br0 vid 99 self", "ip link add link br0 name br0.99 type vlan id 99",
              "ip link set br0.99 up", f"ip addr add {host4(n99, mgmt)}/24 dev br0.99",
              f"ip route replace default via {host4(n99, 1)}"]
    return c


# --------------------------------------------------------------------------- routers
def lan_ifaces(r, d, sec):
    site = ROUTERS[r]["site"]
    if not sec:
        return [(d["lan"], None)]
    return [(f"{d['lan']}.{v}", v) for v in site_vlans(site)]


def router_net(r, d, sec):
    out = [f"# {r}: enlaces del kernel (generado por scripts/generate.py)", f"ip link set {d['lan']} up"]
    if sec:
        for v in site_vlans(ROUTERS[r]["site"]):
            out += [f"ip link add link {d['lan']} name {d['lan']}.{v} type vlan id {v}",
                    f"ip link set {d['lan']}.{v} up"]
    for p in d["peer"]:
        if p["vid"]:
            out += [f"# enlace HQ1<->HQ2 para el area {p['area']}",
                    f"ip link add link {p['parent']} name {p['iface']} type vlan id {p['vid']}",
                    f"ip link set {p['parent']} up", f"ip link set {p['iface']} up"]
    for t in d["tunnels"]:
        out += [f"# Tunel T{t['id']} {r} <-> {t['peer']} via {t['isp'].upper()}"
                + (" (protegido con IPsec)" if sec else " (SIN cifrar - linea base)"),
                f"ip link add {t['name']} type gre local {t['local']} remote {t['remote']} ttl 64 tos inherit","# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado",
                f"ip link set {t['name']} mtu 1400 up"]
    if sec:
        out += [f"ip link set {w['iface']} mtu 1500" for w in d["wan"]]
        out += ["# QoS en la salida WAN + metricas para Prometheus", "bash /etc/andes/qos.sh on",
                "bash /etc/andes/qos.sh metricas >/dev/null 2>&1 &"]
    return "\n".join(out)


def router_qos(r, d):
    kbit = WAN_MBIT["hq" if ROUTERS[r]["site"] == "hq" else "agencia"] * 1000
    o = ["#!/bin/bash", f"# {r}: QoS en la salida WAN (generado). Uso: bash /etc/andes/qos.sh on|off|ver",
         "#   on   colas por clase: HTB (garantia y prioridad) + fq_codel (cola equitativa)",
         "#   off  mismo ancho de banda, UNA sola cola FIFO (comparacion 'sin QoS')",
         f'WAN="{" ".join(w["iface"] for w in d["wan"])}"', f"KBIT={kbit}", "",
         "poner() {", "  for d in $WAN; do", "    tc qdisc del dev $d root 2>/dev/null",
         '    if [ "$1" = off ]; then',
         "      tc qdisc add dev $d root handle 1: htb default 1",
         "      tc class add dev $d parent 1: classid 1:1 htb rate ${KBIT}kbit quantum 1514",
         "      tc qdisc add dev $d parent 1:1 pfifo limit 500", "      continue", "    fi",
         "    tc qdisc add dev $d root handle 1: htb default 30",
         "    tc class add dev $d parent 1: classid 1:1 htb rate ${KBIT}kbit quantum 1514"]
    for cid, nm, g, m, pr in QOS:
        o += [f"    # {nm}: garantiza {g} %, puede usar hasta {m} %",
              f"    tc class add dev $d parent 1:1 classid 1:{cid} htb rate {kbit * g // 100}kbit ceil {kbit * m // 100}kbit prio {pr} quantum 1514",
              f"    tc qdisc add dev $d parent 1:{cid} fq_codel"]
    o += ["    f='tc filter add dev '$d' parent 1: protocol ip'",
          "    $f prio 1 u32 match ip dsfield 0xc0 0xfc flowid 1:10                              # CS6",
          "    $f prio 1 u32 match ip protocol 17 0xff match ip dport 500 0xffff flowid 1:10     # IKE",
          "    $f prio 2 u32 match ip dsfield 0x68 0xfc flowid 1:20                              # AF31",
          "    $f prio 3 u32 match ip dsfield 0x20 0xfc flowid 1:40                              # CS1",
          "  done", "}", "",
          "metricas() {", "  O=/var/lib/node_exporter/textfile/qos.prom", "  while true; do", "    {",
          "      echo '# TYPE andes_qos_bytes counter'", "      echo '# TYPE andes_qos_descartes counter'",
          "      for d in $WAN; do tc -s class show dev $d | awk -v d=$d '",
          "        BEGIN { " + " ".join(f'n["1:{c}"]="{nm}";' for c, nm, *_ in QOS) + " }",
          '        /^class/ { c=($2=="htb") ? n[$3] : "" }',
          '        / Sent / && c!="" { gsub(",","",$7); l="{wan=\\"" d "\\",clase=\\"" c "\\"} "; print "andes_qos_bytes" l $2; print "andes_qos_descartes" l $7 }' + "'",
          "      done", "    } > $O.tmp; mv $O.tmp $O; sleep 5", "  done", "}", "",
          'case "$1" in', '  on|off) poner $1; echo "QoS $1 en: $WAN (${KBIT} kbit/s)" ;;', "  metricas) metricas ;;",
          '  *) for d in $WAN; do echo "== $d"; tc -s class show dev $d; done ;;', "esac"]
    return "\n".join(o)


def router_frr(r, d, sec, routers):
    me = ROUTERS[r]
    site = me["site"]
    area0 = SITES[site]["area"] if sec else 0
    hq = site == "hq"
    o = ["frr defaults traditional", f"hostname {r}", "log stdout informational", "service integrated-vtysh-config", "!"]
    if sec:
        o += ["bfd", " profile rapido", "  detect-multiplier 3", "  receive-interval 300",
              "  transmit-interval 300", " exit", "exit", "!"]
    # loopback
    o += ["interface lo", f" ip address 10.255.255.{me['id']}/32"]
    if sec and me.get("pub"):
        o.append(f" ip address {me['pub']}/32")
    o += [f" ipv6 address fd00:acd:0:ffff::{me['id']}/128", f" ip ospf area {area0}", f" ipv6 ospf6 area {area0}", "exit", "!"]
    # WAN
    for w in d["wan"]:
        o += [f"interface {w['iface']}", f" description WAN {w['isp'].upper()}",
              f" ip address {w['ip']}/{w['plen']}", "exit", "!"]
    # LAN
    for ifc, vid in lan_ifaces(r, d, sec):
        vv = vid or 10
        n4, n6 = v4net(site, vv), v6net(site, vv)
        hostn = me["lan_host"] if sec else 1
        o += [f"interface {ifc}",
              f" description {'VLAN%d %s' % (vid, VLANS[vid][0]) if vid else 'LAN plana (sin VLAN)'}",
              f" ip address {host4(n4, hostn)}/24", f" ipv6 address {host6(n6, hostn)}/64",
              f" ip ospf area {area0}", " ip ospf passive", f" ipv6 ospf6 area {area0}", " ipv6 ospf6 passive",
              " no ipv6 nd suppress-ra", " ipv6 nd ra-interval 10"]
        if sec and hq and vid == 10:      # HQ ADMIN: DHCPv6 con estado
            o += [" ipv6 nd managed-config-flag", f" ipv6 nd prefix {n6} no-autoconfig"]
        elif vid in (50, 99):             # servidores y gestion: direcciones estaticas
            o += [f" ipv6 nd prefix {n6} no-autoconfig"]
        else:                             # SLAAC
            o += [f" ipv6 nd prefix {n6}"]
        if sec and hq:
            o.append(f" ipv6 nd router-preference {'high' if me['prio'] > 100 else 'low'}")
        o += ["exit", "!"]
    # tuneles
    for t in d["tunnels"]:
        o += [f"interface {t['name']}", f" description T{t['id']} hacia {t['peer']} via {t['isp'].upper()}",
              f" ip address {t['ip']}/31", f" ip ospf area {t['area']}", " ip ospf network point-to-point",
              f" ip ospf cost {t['cost']}", f" ipv6 ospf6 area {t['area']}", " ipv6 ospf6 network point-to-point",
              f" ipv6 ospf6 cost {t['cost']}"]
        if sec:
            o += [" ip ospf bfd", " ip ospf bfd profile rapido", " ipv6 ospf6 bfd profile rapido"]
        o += ["exit", "!"]
    # enlace HQ1-HQ2
    for p in d["peer"]:
        o += [f"interface {p['iface']}", f" description Enlace interno R-HQ1 <-> R-HQ2 (area {p['area']})",
              f" ip address {p['ip']}/31", f" ip ospf area {p['area']}", " ip ospf network point-to-point",
              " ip ospf cost 10", f" ipv6 ospf6 area {p['area']}", " ipv6 ospf6 network point-to-point",
              " ipv6 ospf6 cost 10", " ip ospf bfd", " ip ospf bfd profile rapido", " ipv6 ospf6 bfd profile rapido",
              "exit", "!"]
    # OSPF
    abr = sec and hq
    o += ["router ospf", f" ospf router-id 10.255.255.{me['id']}", " log-adjacency-changes"]
    if abr:
        for a, (r4, _) in AREA_RANGES.items():
            o.append(f" area {a} range {r4}")
    o += ["exit", "!", "router ospf6", f" ospf6 router-id 10.255.255.{me['id']}", " log-adjacency-changes"]
    if abr:
        for a, (_, r6) in AREA_RANGES.items():
            o.append(f" area {a} range {r6}")
    o += ["exit", "!"]
    # rutas estaticas
    o.append("! --- rutas estaticas")
    o += ["ip route 10.10.0.0/16 blackhole 250", "ip route 10.255.0.0/16 blackhole 250",
          "ipv6 route fd00:acd::/48 blackhole 250"]
    if hq and sec:
        w = d["wan"][0]
        o += [f"ip route {ISPS[w['isp']]['block']} {w['gw']}", f"ip route {ANDES_PUBLIC} blackhole"]
    elif hq:                          # linea base: unico gateway, ruta por defecto estatica
        o.append(f"ip route 0.0.0.0/0 {d['wan'][0]['gw']}")
    else:
        for k, w in enumerate(d["wan"]):
            o.append(f"ip route 0.0.0.0/0 {w['gw']}" + ("" if k == 0 else " 20"))
        for t in d["tunnels"]:        # cada tunel sale por el ISP que le corresponde
            gw = next(w["gw"] for w in d["wan"] if w["isp"] == t["isp"])
            o.append(f"ip route {t['remote']}/32 {gw}")
    o.append("!")
    if hq and sec:
        o += hq_bgp(r, d)
    return "\n".join(o)


def hq_bgp(r, d):
    me = ROUTERS[r]
    w = d["wan"][0]
    isp = ISPS[w["isp"]]
    other = "r-hq2" if r == "r-hq1" else "r-hq1"
    primary = r == "r-hq1"
    o = ["! --- BGP: AS 65100 multihomed (ISP-A preferido)",
         f"ip prefix-list ANDES-PUBLICO seq 5 permit {ANDES_PUBLIC}",
         "!",
         f"route-map {w['isp'].upper()}-IN permit 10",
         f" set local-preference {200 if primary else 100}", "exit", "!",
         f"route-map {w['isp'].upper()}-OUT permit 10", " match ip address prefix-list ANDES-PUBLICO"]
    if not primary:
        o.append(f" set as-path prepend {ANDES_ASN} {ANDES_ASN}")
    o += ["exit", f"route-map {w['isp'].upper()}-OUT deny 99", "exit", "!",
          f"router bgp {ANDES_ASN}", f" bgp router-id 10.255.255.{me['id']}", " bgp log-neighbor-changes",
          f" neighbor {w['gw']} remote-as {isp['asn']}", f" neighbor {w['gw']} description {w['isp'].upper()}",
          f" neighbor {w['gw']} bfd", f" neighbor 10.255.255.{ROUTERS[other]['id']} remote-as {ANDES_ASN}",
          f" neighbor 10.255.255.{ROUTERS[other]['id']} description iBGP {other}",
          f" neighbor 10.255.255.{ROUTERS[other]['id']} update-source lo",
          " !", " address-family ipv4 unicast", f"  network {ANDES_PUBLIC}",
          f"  neighbor {w['gw']} route-map {w['isp'].upper()}-IN in",
          f"  neighbor {w['gw']} route-map {w['isp'].upper()}-OUT out",
          f"  neighbor 10.255.255.{ROUTERS[other]['id']} next-hop-self", " exit-address-family", "exit", "!"]
    return o


def isp_frr(isp, ifaces, sec):
    d = ISPS[isp]
    o = ["frr defaults traditional", f"hostname {isp}", "log stdout informational", "!"]
    for i in ifaces:
        o += [f"interface {i['iface']}", f" description hacia {i['peer']}", f" ip address {i['ip']}/{i['plen']}", "exit", "!"]
    o += [f"ip route {d['block']} blackhole"]
    if isp == "isp-a":
        o.append(f"ip route {INET_NET} blackhole 250")
    o.append("!")
    if sec:
        bgp_peers = [i for i in ifaces if i["peer"] in ("r-hq1", "r-hq2", "isp-a", "isp-b")]
        o += [f"router bgp {d['asn']}", f" bgp router-id {d['rid']}", " no bgp ebgp-requires-policy",
              " bgp log-neighbor-changes"]
        for p in bgp_peers:
            asn = ANDES_ASN if p["peer"].startswith("r-") else ISPS[p["peer"]]["asn"]
            o += [f" neighbor {p['peer_ip']} remote-as {asn}", f" neighbor {p['peer_ip']} description {p['peer']}"]
            if p["peer"].startswith("r-"):
                o.append(f" neighbor {p['peer_ip']} bfd")
        o += [" !", " address-family ipv4 unicast", f"  network {d['block']}"]
        if isp == "isp-a":
            o.append(f"  network {INET_NET}")
        for p in bgp_peers:
            if p["peer"].startswith("r-"):
                o.append(f"  neighbor {p['peer_ip']} default-originate")
        o += [" exit-address-family", "exit"]
    return "\n".join(o)


def router_swanctl(r, d):
    me = r
    o = ["# IPsec IKEv2 (strongSwan) - P1: cifrado de extremo a extremo del trafico entre sedes",
         "# Modo transporte protegiendo GRE (proto 47): OSPF, IPv4 e IPv6 viajan dentro del tunel cifrado.",
         "# start_action=trap: el kernel nunca envia GRE en claro; el primer paquete dispara la negociacion.",
         "connections {"]
    for t in d["tunnels"]:
        o += [f"  t{t['id']}-{t['peer']} {{", "    version = 2", f"    local_addrs = {t['local']}",
              f"    remote_addrs = {t['remote']}", "    proposals = aes256gcm16-prfsha384-ecp384",
              "    dpd_delay = 5s", "    rekey_time = 4h",
              "    unique = replace",          # evita IKE_SA duplicadas cuando ambos extremos inician (trap)
              "    local {", "      auth = pubkey", f"      certs = {me}.pem", f"      id = {me}.andes.lab", "    }",
              "    remote {", "      auth = pubkey", f"      id = {t['peer']}.andes.lab", "    }",
              "    children {", "      gre {", "        mode = transport",
              "        local_ts = dynamic[gre]", "        remote_ts = dynamic[gre]",
              "        esp_proposals = aes256gcm16-ecp384", "        rekey_time = 1h",
              # ventana anti-replay amplia: con jitter WAN los paquetes ESP llegan desordenados y la
              # ventana por defecto (32) los descartaba como "replay" (hallazgo de la prueba PR-12)
              "        replay_window = 1024",
              "        start_action = trap", "        dpd_action = trap", "      }", "    }", "  }"]
    o.append("}")
    return "\n".join(o)


def router_keepalived(r, d):
    me = ROUTERS[r]
    peer = "r-hq2" if r == "r-hq1" else "r-hq1"
    o = ["# VRRPv3 (keepalived) - P2: gateway redundante de la sede central", "global_defs {",
         f"  router_id {r}", "  vrrp_version 3", "  vrrp_garp_master_delay 1", "  vrrp_garp_master_refresh 10",
         "  enable_script_security", "}"]
    for v in site_vlans("hq"):
        n = v4net("hq", v)
        o += [f"vrrp_instance VLAN{v} {{", "  state BACKUP", f"  interface {d['lan']}.{v}",
              f"  virtual_router_id {v}", f"  priority {me['prio']}", "  advert_int 0.5",
              f"  unicast_src_ip {host4(n, me['lan_host'])}",
              f"  unicast_peer {{\n    {host4(n, ROUTERS[peer]['lan_host'])}\n  }}",
              f"  virtual_ipaddress {{\n    {host4(n, 1)}/24 dev {d['lan']}.{v}\n  }}", "}"]
    return "\n".join(o)


def router_dnsmasq(r, d):
    a, b = ("100", "1ff") if r == "r-hq1" else ("200", "2ff")
    return "\n".join([
        "# DHCPv6 con estado para la VLAN 10 ADMIN de la sede central (rangos separados por router)",
        "port=0", f"interface={d['lan']}.10", "bind-dynamic",
        f"dhcp-range=::{a},::{b},constructor:{d['lan']}.10,64,1h", "log-dhcp", "dhcp-authoritative"])


def router_nft(r, d, sec):
    site = ROUTERS[r]["site"]
    wans = [w["iface"] for w in d["wan"]]
    q = lambda xs: ", ".join(f'"{x}"' for x in xs)
    if not sec:
        return "\n".join([
            "# LINEA BASE: sin filtrado entre segmentos (P4) - solo NAT de salida a Internet",
            "flush ruleset", "table inet andes {", "  chain postrouting {",
            "    type nat hook postrouting priority srcnat; policy accept;",
            f"    oifname {{ {q(wans)} }} ip saddr 10.10.0.0/16 ip daddr != {{ 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 }} masquerade",
            "  }", "}"])

    def nets(vid, fam):
        f = v4net if fam == 4 else v6net
        return ", ".join(str(f(s, vid)) for s in SITES if vid in site_vlans(s))
    lan = [i for i, _ in lan_ifaces(r, d, sec)]
    bgp_peers = [w["gw"] for w in d["wan"]] + (["10.255.255.1", "10.255.255.2"] if site == "hq" else [])
    tunnel_ifs = [t["name"] for t in d["tunnels"]] + [p["iface"] for p in d["peer"]]
    o = [f"# {r} - firewall nftables (generado). P4: segmentacion y minimo privilegio; P1: GRE solo cifrado",
         "flush ruleset", "table inet andes {",
         "  set priv4 { type ipv4_addr; flags interval; elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } }",
         f"  set noc4  {{ type ipv4_addr; flags interval; elements = {{ {v4net('hq', 99)} }} }}",
         f"  set noc6  {{ type ipv6_addr; flags interval; elements = {{ {v6net('hq', 99)} }} }}"]
    for vid, nm in [(10, "adm"), (20, "ops"), (30, "inv")]:
        o += [f"  set {nm}4 {{ type ipv4_addr; flags interval; elements = {{ {nets(vid, 4)} }} }}",
              f"  set {nm}6 {{ type ipv6_addr; flags interval; elements = {{ {nets(vid, 6)} }} }}"]
    o += [f"  set app4 {{ type ipv4_addr; elements = {{ {APP4} }} }}", f"  set app6 {{ type ipv6_addr; elements = {{ {APP6} }} }}",
          f"  set db4  {{ type ipv4_addr; elements = {{ {DB4} }} }}", f"  set db6  {{ type ipv6_addr; elements = {{ {DB6} }} }}",
          "",
          "  chain input {", "    type filter hook input priority filter; policy drop;",
          '    iif "lo" accept', "    ct state established,related accept", "    ct state invalid drop",
          '    iifname "eth0" drop comment "red de gestion Docker: sin servicios"',
          "    meta l4proto icmp accept", "    meta l4proto ipv6-icmp accept",
          "    udp dport { 500, 4500 } accept comment \"IKEv2\"", "    meta l4proto esp accept",
          "    meta l4proto gre meta secpath exists accept comment \"P1: GRE aceptado solo si llego dentro de ESP\"",
          "    meta l4proto gre counter drop comment \"P1: GRE en claro descartado\""]
    if tunnel_ifs:
        o.append(f"    iifname {{ {q(tunnel_ifs)} }} meta l4proto 89 accept comment \"OSPFv2/OSPFv3\"")
    o += ["    udp dport { 3784, 3785, 4784 } accept comment \"BFD\""]
    if site == "hq":
        o += [f"    ip saddr {{ {', '.join(bgp_peers)} }} tcp dport 179 accept comment \"BGP\"",
              f"    iifname {{ {q(lan)} }} meta l4proto 112 accept comment \"VRRP\"",
              f'    iifname "{d["lan"]}.10" udp dport 547 accept comment "DHCPv6"']
    o += ['    ip saddr @noc4 tcp dport { 22, 9100, 9342 } accept comment "gestion y metricas solo desde el NOC"',
          '    ip6 saddr @noc6 tcp dport { 22, 9100, 9342 } accept',
          '    counter comment "input denegado"', "  }", "",
          "  chain forward {", "    type filter hook forward priority filter; policy drop;",
          "    ct state established,related accept",
          '    iifname "eth0" drop', '    oifname "eth0" drop',
          ] + [   # anti-spoofing: cada VLAN solo puede originar trafico de su propia subred
          f'    iifname "{ifc}" ip saddr != {v4net(site, vid)} counter drop comment "anti-spoofing VLAN{vid}"'
          for ifc, vid in lan_ifaces(r, d, sec)] + [
          f'    iifname "{ifc}" ip6 saddr != {{ {v6net(site, vid)}, fe80::/10 }} counter drop'
          for ifc, vid in lan_ifaces(r, d, sec)] + [
          # NOC y retornos de servidores ANTES de "invalid": en HQ hay rutas asimetricas
          # (HQ1 ve solo un sentido del flujo) y conntrack marcaria esos paquetes como INVALID.
          '    ip saddr @noc4 accept comment "NOC: administracion de toda la red"', "    ip6 saddr @noc6 accept"]
    if site == "hq":
        o += ['    ip saddr @app4 tcp sport 8080 accept comment "retorno asimetrico HQ1/HQ2"',
              "    ip6 saddr @app6 tcp sport 8080 accept", "    ip saddr @db4 tcp sport 5432 accept",
              "    ip6 saddr @db6 tcp sport 5432 accept", "    ip saddr @app4 icmp type echo-reply accept",
              "    ip6 saddr @app6 icmpv6 type echo-reply accept",
              # respuestas de gestion hacia el NOC: con un tunel drenado (netops /drain) el retorno
              # de un router de sede llega por el OTRO hub, que no vio el inicio del flujo
              '    ip daddr @noc4 tcp sport { 22, 9100, 9342 } accept comment "retorno asimetrico de gestion al NOC"',
              "    ip6 daddr @noc6 tcp sport { 22, 9100, 9342 } accept",
              "    ip daddr @noc4 icmp type echo-reply accept", "    ip6 daddr @noc6 icmpv6 type echo-reply accept"]
    o += ["    ct state invalid drop",
          '    ip saddr 10.255.255.0/24 ip daddr 10.255.255.0/24 icmp type echo-request accept comment "diagnostico entre loopbacks de routers"',
          "    ip6 saddr fd00:acd:0:ffff::/64 ip6 daddr fd00:acd:0:ffff::/64 icmpv6 type echo-request accept",
          '    # ADMIN: app-guias, BD (consulta) e Internet',
          "    ip saddr @adm4 ip daddr @app4 tcp dport 8080 accept", "    ip6 saddr @adm6 ip6 daddr @app6 tcp dport 8080 accept",
          "    ip saddr @adm4 ip daddr @db4 tcp dport 5432 accept", "    ip6 saddr @adm6 ip6 daddr @db6 tcp dport 5432 accept",
          "    ip saddr @adm4 ip daddr @app4 icmp type echo-request accept",
          "    ip6 saddr @adm6 ip6 daddr @app6 icmpv6 type echo-request accept",
          "    ip saddr @adm4 ip daddr != @priv4 accept",
          '    # OPERACIONES: solo app-guias',
          "    ip saddr @ops4 ip daddr @app4 tcp dport 8080 accept", "    ip6 saddr @ops6 ip6 daddr @app6 tcp dport 8080 accept",
          "    ip saddr @ops4 ip daddr @app4 icmp type echo-request accept",
          "    ip6 saddr @ops6 ip6 daddr @app6 icmpv6 type echo-request accept",
          '    # INVITADOS: solo Internet (nunca la red corporativa)',
          "    ip saddr @inv4 ip daddr != @priv4 accept",
          '    counter comment "forward denegado por la matriz de accesos (P4)"', "  }", "",
          "  # QoS: el router marca en la entrada LAN (frontera de confianza); la marca del equipo se ignora",
          "  chain marcado {", "    type filter hook forward priority mangle; policy accept;",
          f"    iifname != {{ {q(lan)} }} return",
          "    ip dscp set cs0", "    ip6 dscp set cs0",
          "    ip saddr @inv4 ip dscp set cs1", "    ip6 saddr @inv6 ip6 dscp set cs1",
          "    ip saddr != @inv4 ip daddr @app4 ip dscp set af31", "    ip6 saddr != @inv6 ip6 daddr @app6 ip6 dscp set af31",
          "    ip saddr @app4 ip dscp set af31", "    ip6 saddr @app6 ip6 dscp set af31", "  }", "",
          "  chain postrouting {", "    type nat hook postrouting priority srcnat; policy accept;"]
    if site == "hq":
        o.append(f'    oifname "{wans[0]}" ip saddr @priv4 ip daddr != @priv4 snat ip to {ROUTERS[r]["pub"]}')
    else:
        o.append(f"    oifname {{ {q(wans)} }} ip saddr @priv4 ip daddr != @priv4 masquerade")
    o += ["  }", "}"]
    return "\n".join(o)


# --------------------------------------------------------------------------- YAML Containerlab
def graph_labels(n):
    """Datos de dibujo. 'group' lo usa 'containerlab graph' (next-ui) como icono del nodo;
    las etiquetas graph-* las usa el TopoViewer de la extension Containerlab de VS Code."""
    if n.startswith("isp-") or n == "inet":
        lvl, icon, grp = 1, "cloud", "internet"
    elif n in ROUTERS:
        lvl, icon, grp = 2, "router", ROUTERS[n]["site"]
    elif n.startswith("sw-"):
        lvl, icon, grp = 3, "switch", n[3:]
    elif n.startswith("pc-"):
        lvl, icon, grp = 4, "host", n.split("-")[1]
    elif n in ("srv-app", "srv-db", "noc"):
        lvl, icon, grp = 4, "server", "hq"
    else:                                   # contenedores que comparten la red del NOC / srv-db
        lvl, icon, grp = 5, "server", "noc"
    return (f"      group: {icon}\n"
            f"      labels: {{ graph-level: \"{lvl}\", graph-icon: {icon}, graph-group: {grp} }}")


def clab_yaml(lab, profile):
    sec = profile == "andes"
    L = [f"# ANDES CARGO S.A.C. - topologia '{profile}' (GENERADO por scripts/generate.py; no editar a mano)",
         "# " + ("SOLUCION: VLAN, IPsec, OSPF multi-area, BGP doble ISP, VRRP, BFD, firewall y monitoreo"
                 if sec else "LINEA BASE: red plana, GRE sin cifrar, enlace/gateway unico, sin firewall ni monitoreo"),
         f"name: {LAB_NAME}", "mgmt:", f"  network: {LAB_NAME}-mgmt",
         f"  ipv4-subnet: 172.30.{MGMT_ID}.0/24", f"  ipv6-subnet: fd00:ffff:{MGMT_ID}::/64",
         "topology:", "  nodes:"]
    cfg = f"../configs/{profile}"
    for n, d in lab.nodes.items():
        k = d["kind"]
        L.append(f"    {n}:")
        if k == "router":
            L += ["      kind: linux", f"      image: {IMG['router']}", f"      binds: [\"{d['binds'][0]}\"]",
                  "      memory: 256MB"]
        elif k in ("host", "app"):
            L += ["      kind: linux", f"      image: {IMG['app'] if k == 'app' else IMG['host']}", "      memory: 128MB"
                  if k == "host" else "      memory: 256MB"]
            if n == "noc":
                L += ["      ports: " + json.dumps(PORTS)]
            if k == "app":
                db_ip = DB4 if sec else "10.10.1.51"
                L.append(f"      env: {{ DB_DSN: \"host={db_ip} dbname=andes user=app password=app_lab connect_timeout=3\" }}")
        elif k == "postgres":
            L += ["      kind: linux", "      image: postgres:16-alpine", "      network-mode: container:srv-db",
                  "      env: { POSTGRES_PASSWORD: andes_lab, POSTGRES_DB: andes }",
                  "      binds: [\"../services/db/init.sql:/docker-entrypoint-initdb.d/init.sql:ro\"]",
                  "      memory: 256MB"]
        elif k == "prometheus":
            L += ["      kind: linux", "      image: prom/prometheus:v2.55.1", "      network-mode: container:noc",
                  "      binds: [\"../monitoring/prometheus:/etc/prometheus:ro\"]",
                  "      cmd: --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.retention.time=2d "
                  "--web.enable-lifecycle --web.listen-address=:9090", "      memory: 512MB"]
        elif k == "alertmanager":
            L += ["      kind: linux", "      image: prom/alertmanager:v0.27.0", "      network-mode: container:noc",
                  "      binds: [\"../monitoring/alertmanager:/etc/alertmanager:ro\"]",
                  "      cmd: --config.file=/etc/alertmanager/alertmanager.yml", "      memory: 128MB"]
        elif k == "blackbox":
            L += ["      kind: linux", "      image: prom/blackbox-exporter:v0.25.0", "      network-mode: container:noc",
                  "      user: root", "      binds: [\"../monitoring/blackbox:/etc/blackbox:ro\"]",
                  "      cmd: --config.file=/etc/blackbox/blackbox.yml", "      memory: 128MB"]
        elif k == "grafana":
            L += ["      kind: linux", "      image: grafana/grafana:11.3.1", "      network-mode: container:noc",
                  "      env: { GF_SECURITY_ADMIN_PASSWORD: andes, GF_AUTH_ANONYMOUS_ENABLED: \"true\", "
                  "GF_AUTH_ANONYMOUS_ORG_ROLE: Viewer, GF_USERS_DEFAULT_THEME: dark }",
                  "      binds: [\"../monitoring/grafana/provisioning:/etc/grafana/provisioning:ro\", "
                  "\"../monitoring/grafana/dashboards:/var/lib/grafana/dashboards:ro\"]", "      memory: 384MB"]
        elif k == "netops":
            L += ["      kind: linux", f"      image: {IMG['netops']}", "      network-mode: container:noc",
                  f"      binds: [\"{cfg}/inventory.json:/etc/netops/inventory.json:ro\", "
                  f"\"{cfg}/_ssh:/keys:ro\", \"../results/netops:/backups\"]", "      memory: 128MB"]
        elif k == "sdwan":
            L += ["      kind: linux", f"      image: {IMG['netops']}", "      network-mode: container:noc",
                  f"      binds: [\"{cfg}/inventory.json:/etc/netops/inventory.json:ro\", "
                  f"\"{cfg}/_ssh:/keys:ro\", \"../services/sdwan:/sdwan:ro\"]",
                  "      cmd: uvicorn --app-dir /sdwan controlador:app --host 0.0.0.0 --port 8001 --no-access-log",
                  "      memory: 128MB"]
        L.append(graph_labels(n))
        if d.get("exec"):
            L.append("      exec:")
            L += [f"        - {json.dumps(c)}" for c in d["exec"]]
    L.append("  links:")
    L += [f"    - endpoints: [\"{a}\", \"{b}\"]" for a, b in lab.links]
    return "\n".join(L)


# --------------------------------------------------------------------------- Prometheus
def prometheus_yml(inv):
    def blk(job, module, targets, interval="5s"):
        return [f"  - job_name: {job}", f"    scrape_interval: {interval}", "    metrics_path: /probe",
                f"    params: {{ module: [{module}] }}", "    static_configs:"] + targets + [
               "    relabel_configs:", "      - { source_labels: [__address__], target_label: __param_target }",
               "      - { source_labels: [__param_target], target_label: instance }",
               "      - { target_label: __address__, replacement: '127.0.0.1:9115' }"]
    o = ["# GENERADO por scripts/generate.py - Prometheus del NOC (VLAN 99, 10.10.9.20)",
         "global:", "  scrape_interval: 5s", "  evaluation_interval: 5s", "  external_labels: { empresa: andes-cargo }",
         "rule_files: [/etc/prometheus/alerts.yml]",
         "alerting:", "  alertmanagers: [ { static_configs: [ { targets: ['127.0.0.1:9093'] } ] } ]",
         "scrape_configs:", "  - job_name: prometheus", "    static_configs: [ { targets: ['127.0.0.1:9090'] } ]"]
    for job, port in [("node", 9100), ("frr", 9342)]:
        o += [f"  - job_name: {job}", "    static_configs:"]
        for r, d in inv["routers"].items():
            o.append(f"      - {{ targets: ['{d['mgmt']}:{port}'], labels: {{ router: {r}, site: {d['site']} }} }}")
    o += ["  - job_name: sdwan", "    scrape_interval: 5s", "    static_configs: [ { targets: ['127.0.0.1:8001'] } ]"]
    icmp = []
    for s, sd in inv["sites"].items():
        gw = sd["vlans"][99]["v4"].rsplit(".", 1)[0]
        icmp.append(f"      - {{ targets: ['{gw}.1'], labels: {{ site: {s}, rol: gateway }} }}")
        icmp.append(f"      - {{ targets: ['{gw}.5'], labels: {{ site: {s}, rol: switch }} }}")
        if s == "hq":
            icmp.append(f"      - {{ targets: ['{gw}.6'], labels: {{ site: {s}, rol: switch-acceso }} }}")
    for h, d in inv["hosts"].items():
        icmp.append(f"      - {{ targets: ['{d['ip4']}'], labels: {{ site: {d['site']}, rol: {d['rol']}, host: {h} }} }}")
    o += blk("icmp", "icmp", icmp)
    o += blk("icmp6", "icmp6", [f"      - {{ targets: ['{inv['services']['app6']}'], labels: {{ site: hq, rol: srv-app }} }}"])
    o += blk("http", "http_2xx", [f"      - {{ targets: ['http://{inv['services']['app']}:8080/health'], "
                                  "labels: { site: hq, rol: app-guias } }"])
    o += blk("tcp", "tcp_connect", [f"      - {{ targets: ['{inv['services']['db']}:5432'], labels: {{ site: hq, rol: srv-db }} }}"])
    o += blk("inet", "http_2xx", ["      - { targets: ['http://192.0.2.18/'], labels: { site: internet, rol: salida-internet } }"],
             interval="10s")
    return "\n".join(o)


# --------------------------------------------------------------------------- Grafana
def grafana_dashboard():
    pid = iter(range(1, 100))
    UPDOWN = [{"type": "value", "options": {"0": {"text": "CAIDO", "color": "red"},
                                             "1": {"text": "OK", "color": "green"}}}]

    def stat(title, expr, legend, x, y, w, h=4):
        return {"id": next(pid), "type": "stat", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
                "datasource": {"type": "prometheus", "uid": "prometheus"},
                "targets": [{"refId": "A", "expr": expr, "legendFormat": legend, "instant": True}],
                "options": {"colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                            "reduceOptions": {"calcs": ["lastNotNull"]}},
                "fieldConfig": {"defaults": {"mappings": UPDOWN, "color": {"mode": "thresholds"},
                                             "thresholds": {"mode": "absolute", "steps": [
                                                 {"color": "red", "value": None}, {"color": "green", "value": 1}]}},
                                "overrides": []}}

    def ts(title, targets, unit, x, y, w, h=8, kind="timeseries"):
        p = {"id": next(pid), "type": kind, "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
             "datasource": {"type": "prometheus", "uid": "prometheus"},
             "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": l} for i, (e, l) in enumerate(targets)],
             "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2, "fillOpacity": 10}}, "overrides": []},
             "options": {"legend": {"displayMode": "table", "placement": "right", "calcs": ["lastNotNull", "max"]}}}
        if kind == "state-timeline":
            p["fieldConfig"]["defaults"]["mappings"] = [{"type": "value", "options": {"1": {"text": "ACTIVA", "color": "red"}}}]
            p["options"] = {"showValue": "never", "mergeValues": True, "rowHeight": 0.8}
        return p

    panels = [
        stat("Sedes (gateway VLAN 99)", 'min by (site) (probe_success{job="icmp", rol="gateway"})', "{{site}}", 0, 0, 10),
        stat("Servicios centrales", 'probe_success{job=~"http|tcp|inet"}', "{{rol}}", 10, 0, 7),
        stat("Sesiones BGP", "frr_bgp_peer_state", "{{router}} -> {{peer}}", 17, 0, 7),
        stat("Tuneles IPsec (P1)", "andes_ipsec_sa_up", "{{router}} {{conn}}", 0, 4, 24, 5),
        ts("Alertas activas (linea de tiempo - P3)", [('ALERTS{alertstate="firing"}', "{{alertname}} {{site}} {{router}} {{conn}}")],
           "none", 0, 9, 24, 7, kind="state-timeline"),
        ts("Latencia NOC -> gateway de cada sede (RTT)",
           [('probe_icmp_duration_seconds{phase="rtt", rol="gateway"}', "{{site}}")], "s", 0, 16, 12),
        ts("Trafico cifrado ESP por tunel (salida)", [("rate(andes_ipsec_child_bytes_out[30s]) * 8", "{{router}} {{conn}}")],
           "bps", 12, 16, 12),
        ts("Trafico WAN por router", [('rate(node_network_transmit_bytes_total{device=~"eth1|eth2", router=~"r-.*"}[30s]) * 8',
                                      "{{router}} {{device}} TX"),
                                     ('rate(node_network_receive_bytes_total{device=~"eth1|eth2", router=~"r-.*"}[30s]) * 8',
                                      "{{router}} {{device}} RX")], "bps", 0, 24, 12),
        ts("Adyacencias OSPF por router", [("sum by (router) (frr_ospf_neighbor_adjacencies)", "{{router}}")], "none", 12, 24, 12),
        ts("Disponibilidad de equipos (sondeo ICMP)", [('probe_success{job="icmp"}', "{{site}} {{rol}} {{instance}}")],
           "none", 0, 32, 24, 9, kind="state-timeline"),
    ]
    panels[-1]["fieldConfig"]["defaults"]["mappings"] = UPDOWN
    # --- v2: SD-WAN y QoS
    panels += [
        ts("SD-WAN: RTT medido por tunel", [("andes_sdwan_rtt_ms", "{{site}} {{tunel}} ({{isp}})")], "ms", 0, 41, 12),
        ts("SD-WAN: perdida por tunel", [("andes_sdwan_perdida_pct", "{{site}} {{tunel}} ({{isp}})")], "percent", 12, 41, 12),
        ts("SD-WAN: tunel elegido (1 = en uso)", [("andes_sdwan_elegido", "{{site}} {{tunel}} ({{isp}})")], "none", 0, 49, 24, 6,
           kind="state-timeline"),
        ts("QoS: trafico de salida por clase - Arequipa", [('sum by (clase) (rate(andes_qos_bytes{router="r-aqp"}[30s])) * 8', "{{clase}}")],
           "bps", 0, 55, 12),
        ts("QoS: descartes por clase - Arequipa", [('sum by (clase) (rate(andes_qos_descartes{router="r-aqp"}[30s]))', "{{clase}}")],
           "pps", 12, 55, 12),
    ]
    panels[-3]["fieldConfig"]["defaults"]["mappings"] = [{"type": "value", "options": {
        "1": {"text": "EN USO", "color": "green"}, "0": {"text": "en espera", "color": "gray"}}}]
    return {"uid": "andes-noc", "title": "ANDES CARGO - NOC (v2)", "timezone": "browser", "refresh": "5s",
            "time": {"from": "now-15m", "to": "now"}, "schemaVersion": 39, "version": 1,
            "tags": ["andes", "noc"], "panels": panels}


# --------------------------------------------------------------------------- main
def main():
    profiles = ["andes"]
    (ROOT / "results" / "netops").mkdir(parents=True, exist_ok=True)
    for p in profiles:
        lab = build(p)
        for rel, content in lab.files.items():
            path = ROOT / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        print(f"[{p}] {len(lab.nodes)} nodos, {len(lab.links)} enlaces, {len(lab.files)} archivos")


if __name__ == "__main__":
    main()
