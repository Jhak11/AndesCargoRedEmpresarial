# r-hq2: enlaces del kernel (generado por scripts/generate.py)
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
# Tunel T3 r-hq2 <-> r-aqp via ISP-B (protegido con IPsec)
ip link add gre3 type gre local 203.0.113.2 remote 203.0.113.6 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre3 mtu 1400 up
# Tunel T5 r-hq2 <-> r-jul via ISP-B (protegido con IPsec)
ip link add gre5 type gre local 203.0.113.2 remote 203.0.113.10 ttl 64 tos inherit
# tos inherit: copia la marca DSCP a la cabecera exterior; asi la cola WAN clasifica aun cifrado
ip link set gre5 mtu 1400 up
ip link set eth1 mtu 1500
# QoS en la salida WAN + metricas para Prometheus
bash /etc/andes/qos.sh on
bash /etc/andes/qos.sh metricas >/dev/null 2>&1 &
