# ANDES CARGO - netops-api (automatizacion de red, VLAN 99 GESTION)
FROM python:3.12-alpine

RUN apk add --no-cache openssh-client \
    && pip install --no-cache-dir fastapi==0.115.6 "uvicorn==0.32.1" httpx==0.28.1

WORKDIR /app
COPY netops.py .

LABEL org.opencontainers.image.title="andes-netops" \
      org.opencontainers.image.description="API REST de automatizacion de red - laboratorio ANDES CARGO"

EXPOSE 8000
CMD ["uvicorn", "netops:app", "--host", "0.0.0.0", "--port", "8000"]
