# ANDES CARGO - imagen de router/firewall/concentrador VPN
# FRR (OSPFv2/OSPFv3/BGP/BFD) + strongSwan (IPsec IKEv2) + keepalived (VRRP)
# + nftables (firewall/NAT) + exporters Prometheus + sshd (gestion / netops-api)
FROM quay.io/frrouting/frr:10.2.1

ARG FRR_EXPORTER_VERSION=1.12.0

RUN apk add --no-cache \
        strongswan keepalived nftables iproute2 iproute2-tc iputils \
        tcpdump iperf3 curl bash openssh-server prometheus-node-exporter \
        dnsmasq \
    && wget -qO- "https://github.com/tynany/frr_exporter/releases/download/v${FRR_EXPORTER_VERSION}/frr_exporter-${FRR_EXPORTER_VERSION}.linux-amd64.tar.gz" \
       | tar -xz -C /tmp \
    && mv /tmp/frr_exporter-*/frr_exporter /usr/local/bin/ \
    && rm -rf /tmp/frr_exporter-* \
    && ssh-keygen -A \
    && mkdir -p /var/lib/node_exporter/textfile /root/.ssh \
    && chmod 700 /root/.ssh

COPY andes-start.sh /usr/local/bin/andes-start.sh
COPY ipsec-textfile.sh /usr/local/bin/ipsec-textfile.sh
RUN chmod +x /usr/local/bin/*.sh

LABEL org.opencontainers.image.title="andes-router" \
      org.opencontainers.image.description="Router FRR + strongSwan + keepalived + nftables para el laboratorio ANDES CARGO"

ENTRYPOINT ["/sbin/tini", "--", "/usr/local/bin/andes-start.sh"]
