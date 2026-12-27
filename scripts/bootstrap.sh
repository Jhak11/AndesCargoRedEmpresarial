#!/bin/bash
# Prepara el laboratorio: llave SSH de netops-api, PKI IPsec y configuraciones generadas.
# Uso (Git Bash, desde la raiz del proyecto):  bash scripts/bootstrap.sh
set -e
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
P=$(pwd -W 2>/dev/null || pwd)

# 1. Llave SSH (ed25519) que usa netops-api para administrar los routers
docker run --rm -v "$P:/lab" --entrypoint sh andes/andes-router:v1 -c '
  mkdir -p /lab/configs/andes/_ssh
  [ -f /lab/configs/andes/_ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N "" -C netops@andes.lab -f /lab/configs/andes/_ssh/id_ed25519
  chmod 600 /lab/configs/andes/_ssh/id_ed25519; echo "llave SSH lista"'

# 2. PKI del laboratorio (CA propia + un certificado por router que termina tuneles)
if [ ! -f configs/andes/_ca/ca.pem ]; then
  bash scripts/gen-pki.sh configs/andes r-hq1 r-hq2 r-cd r-aqp r-jul r-cus
fi

# 3. Configuraciones, topologias e inventarios
python scripts/generate.py
