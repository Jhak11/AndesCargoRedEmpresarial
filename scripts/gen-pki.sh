#!/bin/bash
# Genera la mini PKI del laboratorio (CA + certificado por router) con la herramienta
# `pki` de strongSwan, ejecutandose dentro de la imagen andes-router.
# Uso: scripts/gen-pki.sh <dir-configs> <nodo1> <nodo2> ...
#   ej: scripts/gen-pki.sh configs/andes r-hq1 r-hq2 r-cd r-aqp r-jul r-cus
# Resultado: <dir-configs>/<nodo>/ipsec/{x509ca/ca.pem, x509/<nodo>.pem, private/<nodo>.key}
# Identidad IKE de cada router: <nodo>.andes.lab
# NOTA: llaves solo para laboratorio; no reutilizar en produccion.
set -e
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
OUT=$1; shift
# Todo se escribe desde el contenedor (Git Bash no puede crear archivos en rutas con tildes)
docker run --rm -v "$(pwd -W 2>/dev/null || pwd):/lab" --entrypoint bash andes/andes-router:v1 -c '
set -e
mkdir -p /lab/'"$OUT"'/_ca
cd /lab/'"$OUT"'
if [ ! -f _ca/ca.key ]; then
  pki --gen --type ecdsa --size 384 --outform pem > _ca/ca.key
  pki --self --ca --lifetime 3650 --in _ca/ca.key --type ecdsa \
      --dn "C=PE, O=ANDES CARGO SAC, CN=ANDES CARGO Root CA (lab)" --outform pem > _ca/ca.pem
  echo "CA creada"
fi
for n in '"$*"'; do
  mkdir -p $n/ipsec/x509 $n/ipsec/x509ca $n/ipsec/private
  pki --gen --type ecdsa --size 384 --outform pem > $n/ipsec/private/$n.key
  pki --req --type priv --in $n/ipsec/private/$n.key \
      --dn "C=PE, O=ANDES CARGO SAC, CN=$n.andes.lab" --san $n.andes.lab --outform pem \
    | pki --issue --cacert _ca/ca.pem --cakey _ca/ca.key --type pkcs10 --lifetime 730 \
          --flag serverAuth --flag ikeIntermediate --san $n.andes.lab --outform pem > $n/ipsec/x509/$n.pem
  cp _ca/ca.pem $n/ipsec/x509ca/ca.pem
  echo "certificado: $n.andes.lab"
done
'
