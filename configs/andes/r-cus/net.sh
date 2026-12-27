# r-cus: enlaces del kernel (generado por scripts/generate.py)
ip link set eth2 up
ip link add link eth2 name eth2.10 type vlan id 10
ip link set eth2.10 up
ip link add link eth2 name eth2.20 type vlan id 20
ip link set eth2.20 up
ip link add link eth2 name eth2.30 type vlan id 30
ip link set eth2.30 up
ip link add link eth2 name eth2.99 type vlan id 99
ip link set eth2.99 up
# Tunel T6 r-cus <-> r-hq1 via ISP-A (protegido con IPsec)
ip link add gre6 type gre local 198.51.100.18 remote 198.51.100.2 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre6 mtu 1400 up
ip link set eth1 mtu 1500
# QoS en la salida WAN + metricas para Prometheus
bash /etc/andes/qos.sh on
bash /etc/andes/qos.sh metricas >/dev/null 2>&1 &
