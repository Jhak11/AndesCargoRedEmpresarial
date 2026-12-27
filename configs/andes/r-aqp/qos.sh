#!/bin/bash
# r-aqp: QoS en la salida WAN (generado). Uso: bash /etc/andes/qos.sh on|off|ver
#   on   colas por clase: HTB (garantia y prioridad) + fq_codel (cola equitativa)
#   off  mismo ancho de banda, UNA sola cola FIFO (comparacion 'sin QoS')
WAN="eth1 eth2"
KBIT=50000

poner() {
  for d in $WAN; do
    tc qdisc del dev $d root 2>/dev/null
    if [ "$1" = off ]; then
      tc qdisc add dev $d root handle 1: htb default 1
      tc class add dev $d parent 1: classid 1:1 htb rate ${KBIT}kbit quantum 1514
      tc qdisc add dev $d parent 1:1 pfifo limit 500
      continue
    fi
    tc qdisc add dev $d root handle 1: htb default 30
    tc class add dev $d parent 1: classid 1:1 htb rate ${KBIT}kbit quantum 1514
    # control: garantiza 10 %, puede usar hasta 30 %
    tc class add dev $d parent 1:1 classid 1:10 htb rate 5000kbit ceil 15000kbit prio 0 quantum 1514
    tc qdisc add dev $d parent 1:10 fq_codel
    # app-guias: garantiza 40 %, puede usar hasta 95 %
    tc class add dev $d parent 1:1 classid 1:20 htb rate 20000kbit ceil 47500kbit prio 1 quantum 1514
    tc qdisc add dev $d parent 1:20 fq_codel
    # resto: garantiza 40 %, puede usar hasta 100 %
    tc class add dev $d parent 1:1 classid 1:30 htb rate 20000kbit ceil 50000kbit prio 2 quantum 1514
    tc qdisc add dev $d parent 1:30 fq_codel
    # invitados: garantiza 10 %, puede usar hasta 100 %
    tc class add dev $d parent 1:1 classid 1:40 htb rate 5000kbit ceil 50000kbit prio 3 quantum 1514
    tc qdisc add dev $d parent 1:40 fq_codel
    f='tc filter add dev '$d' parent 1: protocol ip'
    $f prio 1 u32 match ip dsfield 0xc0 0xfc flowid 1:10                              # CS6
    $f prio 1 u32 match ip protocol 17 0xff match ip dport 500 0xffff flowid 1:10     # IKE
    $f prio 2 u32 match ip dsfield 0x68 0xfc flowid 1:20                              # AF31
    $f prio 3 u32 match ip dsfield 0x20 0xfc flowid 1:40                              # CS1
  done
}

metricas() {
  O=/var/lib/node_exporter/textfile/qos.prom
  while true; do
    {
      echo '# TYPE andes_qos_bytes counter'
      echo '# TYPE andes_qos_descartes counter'
      for d in $WAN; do tc -s class show dev $d | awk -v d=$d '
        BEGIN { n["1:10"]="control"; n["1:20"]="app-guias"; n["1:30"]="resto"; n["1:40"]="invitados"; }
        /^class/ { c=($2=="htb") ? n[$3] : "" }
        / Sent / && c!="" { gsub(",","",$7); l="{wan=\"" d "\",clase=\"" c "\"} "; print "andes_qos_bytes" l $2; print "andes_qos_descartes" l $7 }'
      done
    } > $O.tmp; mv $O.tmp $O; sleep 5
  done
}

case "$1" in
  on|off) poner $1; echo "QoS $1 en: $WAN (${KBIT} kbit/s)" ;;
  metricas) metricas ;;
  *) for d in $WAN; do echo "== $d"; tc -s class show dev $d; done ;;
esac
