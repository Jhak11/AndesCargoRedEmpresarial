# r-jul: enlaces del kernel (generado por scripts/generate.py)
ip link set eth3 up
ip link add link eth3 name eth3.10 type vlan id 10
ip link set eth3.10 up
ip link add link eth3 name eth3.20 type vlan id 20
ip link set eth3.20 up
ip link add link eth3 name eth3.30 type vlan id 30
ip link set eth3.30 up
ip link add link eth3 name eth3.99 type vlan id 99
ip link set eth3.99 up
# Tunel T4 r-jul <-> r-hq1 via ISP-A (protegido con IPsec)
ip link add gre4 type gre local 198.51.100.14 remote 198.51.100.2 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre4 mtu 1400 up
# Tunel T5 r-jul <-> r-hq2 via ISP-B (protegido con IPsec)
ip link add gre5 type gre local 203.0.113.10 remote 203.0.113.2 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre5 mtu 1400 up
ip link set eth1 mtu 1500
ip link set eth2 mtu 1500
# QoS en la salida WAN + metricas para Prometheus
bash /etc/andes/qos.sh on
bash /etc/andes/qos.sh metricas >/dev/null 2>&1 &
