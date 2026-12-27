#!/bin/bash
# Exporta el estado de los tuneles IPsec (strongSwan) como metricas Prometheus
# mediante el textfile collector de node_exporter.
#   andes_ipsec_sa_up{conn="..."}            1 = IKE SA ESTABLISHED y CHILD SA INSTALLED
#   andes_ipsec_child_bytes_in/out{conn=...} contadores de bytes cifrados
OUT=/var/lib/node_exporter/textfile/ipsec.prom
while true; do
  tmp=$(mktemp)
  {
    echo "# HELP andes_ipsec_sa_up Tunel IPsec establecido (1) o caido (0)"
    echo "# TYPE andes_ipsec_sa_up gauge"
    echo "# HELP andes_ipsec_child_bytes_in Bytes ESP recibidos por CHILD SA"
    echo "# TYPE andes_ipsec_child_bytes_in counter"
    echo "# HELP andes_ipsec_child_bytes_out Bytes ESP enviados por CHILD SA"
    echo "# TYPE andes_ipsec_child_bytes_out counter"
    conns=$(swanctl --list-conns 2>/dev/null | grep -E '^[A-Za-z0-9_-]+:' | cut -d: -f1)
    sas=$(swanctl --list-sas 2>/dev/null)
    for c in $conns; do
      block=$(echo "$sas" | awk -v c="$c" '$1==c":"{f=1;print;next} /^[A-Za-z0-9_-]+:/{f=0} f')
      up=0
      if echo "$block" | head -1 | grep -q ESTABLISHED && echo "$block" | grep -q INSTALLED; then up=1; fi
      echo "andes_ipsec_sa_up{conn=\"$c\"} $up"
      # formato swanctl: "in  cb926a2c,    124 bytes,     2 packets"
      bin=$(echo "$block" | grep -oE '^ +in +[0-9a-f]+[^,]*, +[0-9]+ bytes' | grep -oE '[0-9]+ bytes' | awk '{s+=$1} END{print s+0}')
      bout=$(echo "$block" | grep -oE '^ +out +[0-9a-f]+[^,]*, +[0-9]+ bytes' | grep -oE '[0-9]+ bytes' | awk '{s+=$1} END{print s+0}')
      echo "andes_ipsec_child_bytes_in{conn=\"$c\"} ${bin:-0}"
      echo "andes_ipsec_child_bytes_out{conn=\"$c\"} ${bout:-0}"
    done
  } > "$tmp"
  mv "$tmp" "$OUT"
  sleep 5
done
