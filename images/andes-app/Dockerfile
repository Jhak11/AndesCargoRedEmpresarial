# ANDES CARGO - app-guias (servicio de negocio en la VLAN 50 SERVIDORES)
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends iproute2 iputils-ping curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir fastapi==0.115.6 "uvicorn[standard]==0.32.1" "psycopg[binary]==3.2.3"

WORKDIR /app
COPY app.py run.py ./

LABEL org.opencontainers.image.title="andes-app" \
      org.opencontainers.image.description="API de registro y consulta de guias - laboratorio ANDES CARGO"

EXPOSE 8080
# dual-stack: socket IPv4 + socket IPv6 en el puerto 8080
CMD ["python", "run.py"]
