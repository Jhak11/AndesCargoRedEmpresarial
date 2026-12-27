#!/bin/bash
# Construye las 4 imagenes propias y permite llevarlas a otra PC.
#   bash scripts/images.sh build           # construye andes/andes-*:v1 (local)  <- camino normal
#   bash scripts/images.sh save            # exporta las 4 imagenes a dist/andes-images-v1.tar.gz
#   bash scripts/images.sh load [archivo]  # importa ese archivo en otra PC (sin compilar ni Internet)
# Opcional (no usado en el proyecto: la cuenta gratuita de Docker Hub deja los repositorios publicos):
#   bash scripts/images.sh push <usuario>  # etiqueta <usuario>/andes-*:v1 y hace push (docker login)
#   bash scripts/images.sh pull <usuario>  # luego: ANDES_DOCKER_USER=<usuario> python scripts/generate.py
set -e
cd "$(dirname "$0")/.."
IMGS="andes-router andes-host andes-app andes-netops"
OUT="dist/andes-images-v1.tar.gz"
# Git Bash no puede crear archivos en rutas con tildes: la escritura la hacen docker y Python de Windows
case "$1" in
  build)
    for i in $IMGS; do echo "== build $i"; docker build -t andes/$i:v1 images/$i; done ;;
  save)
    python -c "import os; os.makedirs('dist', exist_ok=True)"
    echo "== docker save $(for i in $IMGS; do printf 'andes/%s:v1 ' $i; done)"
    # docker.exe tampoco abre la ruta con tildes (-o falla): se transmite por stdout a Python
    docker save $(for i in $IMGS; do echo andes/$i:v1; done) | python -c "
import gzip, shutil, os, sys
with gzip.open('$OUT', 'wb', compresslevel=6) as g:
    shutil.copyfileobj(sys.stdin.buffer, g, 1 << 20)
print('== $OUT', round(os.path.getsize('$OUT') / 2**20), 'MB')" ;;
  load)
    # idem: Python lee el archivo y docker load lo recibe por stdin
    python -c "
import gzip, shutil, sys
with gzip.open(sys.argv[1], 'rb') as f:
    shutil.copyfileobj(f, sys.stdout.buffer, 1 << 20)" "${2:-$OUT}" | docker load ;;
  push)
    [ -z "$2" ] && { echo "uso: $0 push <usuario-dockerhub>"; exit 1; }
    for i in $IMGS; do
      docker tag andes/$i:v1 "$2/$i:v1" && docker tag andes/$i:v1 "$2/$i:latest"
      docker push "$2/$i:v1" && docker push "$2/$i:latest"
    done ;;
  pull)
    [ -z "$2" ] && { echo "uso: $0 pull <usuario-dockerhub>"; exit 1; }
    for i in $IMGS; do docker pull "$2/$i:v1"; done ;;
  *) echo "uso: $0 build | save | load [archivo] | push <usuario> | pull <usuario>"; exit 1 ;;
esac
