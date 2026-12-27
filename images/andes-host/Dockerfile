# ANDES CARGO - equipo final / switch de acceso / host de pruebas
# Se usa como PC de usuario (ADMIN/OPERACIONES/INVITADOS), como switch
# Linux bridge con vlan_filtering (802.1Q) y como generador de pruebas.
FROM alpine:3.20

RUN apk add --no-cache iproute2 iproute2-tc iputils bash curl iperf3 nmap nmap-ncat \
        tcpdump netcat-openbsd bind-tools dhcpcd jq python3 \
    && echo 'PS1="\h:\w# "' >> /etc/profile

LABEL org.opencontainers.image.title="andes-host" \
      org.opencontainers.image.description="Host/switch de pruebas para el laboratorio ANDES CARGO"

CMD ["sleep", "infinity"]
