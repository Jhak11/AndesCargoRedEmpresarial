#!/bin/bash
# Ejecuta Containerlab dentro de un contenedor (Docker Desktop + WSL2, sin instalar Ubuntu).
# Uso (Git Bash):  ./clab.sh deploy -t topologies/andes2.clab.yml
#                  ./clab.sh destroy -t topologies/andes2.clab.yml --cleanup
#                  ./clab.sh inspect --all
#
# Docker Desktop expone las unidades de Windows al daemon en /run/desktop/mnt/host/<unidad>.
# Montamos el proyecto en esa MISMA ruta dentro del contenedor de containerlab, de modo que
# las rutas absolutas que containerlab entrega al daemon (binds) existan para el daemon.
set -e
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"
WIN=$(pwd -W 2>/dev/null || pwd)                  # C:/Users/... (Git Bash) o /home/... (Linux)
if [[ "$WIN" =~ ^([A-Za-z]):/(.*)$ ]]; then
  DRIVE=$(echo "${BASH_REMATCH[1]}" | tr 'A-Z' 'a-z')
  DP="/run/desktop/mnt/host/$DRIVE/${BASH_REMATCH[2]}"
else
  DP="$WIN"
fi
TTY=""; [ -t 0 ] && TTY="-t"
# 'graph' sirve una pagina web: se publica el puerto 50080 en Windows (con --network host
# quedaria solo dentro de la VM de WSL). Solo necesita docker.sock y el archivo de topologia.
#   ./clab.sh graph -t topologies/andes2.clab.yml   ->  http://localhost:50080   (Ctrl+C para salir)
NET="--network host --pid host"
[ "$1" = "graph" ] && NET="-p 50080:50080"
exec docker run --rm -i $TTY --privileged $NET \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /var/run/netns:/var/run/netns \
  -v /var/lib/docker/containers:/var/lib/docker/containers \
  -v "$WIN:$DP" -w "$DP" \
  ghcr.io/srl-labs/clab:latest containerlab "$@"
