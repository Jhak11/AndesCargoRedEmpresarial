# r-hq1: enlaces del kernel (generado por scripts/generate.py)
ip link set eth2 up
ip link add link eth2 name eth2.10 type vlan id 10
ip link set eth2.10 up
ip link add link eth2 name eth2.20 type vlan id 20
ip link set eth2.20 up
ip link add link eth2 name eth2.30 type vlan id 30
ip link set eth2.30 up
ip link add link eth2 name eth2.50 type vlan id 50
ip link set eth2.50 up
ip link add link eth2 name eth2.99 type vlan id 99
ip link set eth2.99 up
# enlace HQ1<->HQ2 para el area 10
ip link add link eth3 name eth3.110 type vlan id 110
ip link set eth3 up
ip link set eth3.110 up
# enlace HQ1<->HQ2 para el area 20
ip link add link eth3 name eth3.120 type vlan id 120
ip link set eth3 up
ip link set eth3.120 up
# Tunel T1 r-hq1 <-> r-cd via ISP-A (protegido con IPsec)
ip link add gre1 type gre local 198.51.100.2 remote 198.51.100.6 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre1 mtu 1400 up
# Tunel T2 r-hq1 <-> r-aqp via ISP-A (protegido con IPsec)
ip link add gre2 type gre local 198.51.100.2 remote 198.51.100.10 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre2 mtu 1400 up
# Tunel T4 r-hq1 <-> r-jul via ISP-A (protegido con IPsec)
ip link add gre4 type gre local 198.51.100.2 remote 198.51.100.14 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre4 mtu 1400 up
# Tunel T6 r-hq1 <-> r-cus via ISP-A (protegido con IPsec)
ip link add gre6 type gre local 198.51.100.2 remote 198.51.100.18 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre6 mtu 1400 up
ip link set eth1 mtu 1500
# QoS en la salida WAN + metricas para Prometheus
bash /etc/andes/qos.sh on
bash /etc/andes/qos.sh metricas >/dev/null 2>&1 &
