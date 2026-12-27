#!/bin/bash
# Arranque del router ANDES CARGO.
# Configuracion especifica del nodo montada en /etc/andes (bind de Containerlab):
#   net.sh           enlaces del kernel (VLAN, GRE, bridges) - opcional
#   frr.conf         configuracion FRR (direcciones, OSPF, BGP, BFD)
#   daemons          demonios FRR - opcional (por defecto ospfd/ospf6d/bgpd/bfdd/staticd)
#   nftables.nft     firewall/NAT - opcional
#   swanctl.conf + ipsec/{x509,x509ca,private}   IPsec - opcional
#   keepalived.conf  VRRP - opcional
#   authorized_keys  llaves SSH de netops-api - opcional
set -u
CFG=/etc/andes
log() { echo "[andes-start] $*"; }

# 1. Esperar a que Containerlab conecte todas las interfaces (CLAB_INTFS)
want=${CLAB_INTFS:-0}
for i in $(seq 1 120); do
  have=$(ls /sys/class/net | grep -cE '^eth[1-9][0-9]*$')
  [ "$have" -ge "$want" ] && break
  sleep 0.5
done
log "interfaces de datos: $have/$want"

# eth0 es la red de gestion de Containerlab/Docker (solo para publicar puertos al
# anfitrion). Se elimina su ruta por defecto para que el trafico del laboratorio
# nunca salga por ella: el plano de datos usa exclusivamente eth1..ethN.
ip route del default dev eth0 2>/dev/null
ip -6 route del default dev eth0 2>/dev/null
sysctl -qw net.ipv6.conf.eth0.accept_ra=0 2>/dev/null

# 2. Kernel: forwarding IPv4/IPv6
sysctl -qw net.ipv4.ip_forward=1
sysctl -qw net.ipv6.conf.all.forwarding=1
sysctl -qw net.ipv4.conf.all.rp_filter=0
sysctl -qw net.ipv4.conf.default.rp_filter=0

# 3. Enlaces especificos del nodo
[ -f $CFG/net.sh ] && { log "net.sh"; bash $CFG/net.sh; }
# rp_filter efectivo = max(all, interfaz): se desactiva en cada interfaz porque en HQ hay
# rutas asimetricas legitimas (HQ1<->HQ2) y el anti-spoofing lo hace nftables por VLAN.
for f in /proc/sys/net/ipv4/conf/*/rp_filter; do echo 0 > "$f"; done

# 4. Firewall
if [ -f $CFG/nftables.nft ]; then
  nft -f $CFG/nftables.nft && log "nftables cargado" || log "ERROR nftables"
fi

# 5. IPsec (strongSwan / swanctl)
if [ -f $CFG/swanctl.conf ]; then
  mkdir -p /etc/swanctl/conf.d
  cp $CFG/swanctl.conf /etc/swanctl/conf.d/andes.conf
  [ -d $CFG/ipsec ] && cp -r $CFG/ipsec/. /etc/swanctl/
  chmod 600 /etc/swanctl/private/* 2>/dev/null
  CHARON=$(ls /usr/libexec/ipsec/charon /usr/lib/strongswan/charon 2>/dev/null | head -1)
  $CHARON >/var/log/charon.log 2>&1 &
  for i in $(seq 1 20); do [ -S /var/run/charon.vici ] && break; sleep 0.5; done
  swanctl --load-all >/var/log/swanctl-load.log 2>&1 && log "swanctl cargado" || log "ERROR swanctl"
  /usr/local/bin/ipsec-textfile.sh &
fi

# 6-7. VRRP y DHCPv6: necesitan las direcciones LAN, que asigna FRR (zebra) al arrancar.
# Se lanzan en segundo plano cuando todas las unicast_src_ip existen en el kernel.
if [ -f $CFG/keepalived.conf ] || [ -f $CFG/dnsmasq.conf ]; then
  (
    srcs=$(grep -oE 'unicast_src_ip [0-9.]+' $CFG/keepalived.conf 2>/dev/null | awk '{print $2}')
    for i in $(seq 1 90); do
      ok=1; for a in $srcs; do ip -4 addr | grep -q "inet $a/" || ok=0; done
      [ $ok = 1 ] && break; sleep 1
    done
    if [ -f $CFG/keepalived.conf ]; then
      # keepalived rechaza archivos ejecutables (los binds desde Windows llegan 0777): copia con 0644
      mkdir -p /etc/keepalived
      install -m 0644 $CFG/keepalived.conf /etc/keepalived/keepalived.conf
      keepalived -f /etc/keepalived/keepalived.conf -l -D && log "keepalived iniciado"
    fi
    [ -f $CFG/dnsmasq.conf ] && dnsmasq -C $CFG/dnsmasq.conf && log "dnsmasq iniciado"
  ) &
fi

# 8. Gestion: SSH y exporters Prometheus
if [ -f $CFG/authorized_keys ]; then
  cp $CFG/authorized_keys /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
fi
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
/usr/sbin/sshd
node_exporter --web.listen-address=:9100 \
  --collector.textfile.directory=/var/lib/node_exporter/textfile >/dev/null 2>&1 &

# 9. FRR
if [ -f $CFG/daemons ]; then
  cp $CFG/daemons /etc/frr/daemons
else
  sed -i -e 's/^ospfd=no/ospfd=yes/' -e 's/^ospf6d=no/ospf6d=yes/' -e 's/^bgpd=no/bgpd=yes/' \
         -e 's/^bfdd=no/bfdd=yes/' /etc/frr/daemons
  grep -q '^staticd=' /etc/frr/daemons || echo 'staticd=yes' >> /etc/frr/daemons
fi
[ -f $CFG/frr.conf ] && cp $CFG/frr.conf /etc/frr/frr.conf
: > /etc/frr/vtysh.conf
chown -R frr:frr /etc/frr
( sleep 8; frr_exporter --web.listen-address=:9342 \
    --collector.bfd --collector.ospf --collector.bgp >/dev/null 2>&1 ) &

log "iniciando FRR"
exec /usr/lib/frr/docker-start
