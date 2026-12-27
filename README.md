# ANDES CARGO v2: EtherChannel, QoS y SD-WAN

Copia del laboratorio original con tres temas más del curso. El proyecto original (`ProyectoRedDocker`) no se modificó y sigue siendo la versión principal, con su línea base.

| Tema | Problema que resuelve | Dónde está |
|---|---|---|
| **EtherChannel (LACP)** | Un cable cortado entre switches deja sin red a los usuarios de Lima | `sw-hq` ↔ `sw-hq2` (switch nuevo), interfaz `po1` |
| **QoS** | Los invitados llenan el enlace y app-guias se vuelve lenta | `qos.sh` y `nftables.nft` de cada router |
| **SD-WAN** | Un ISP lento, pero no caído, sigue recibiendo el tráfico | `services/sdwan/controlador.py` (contenedor `sdwan`) |

**Presentación:** `informe/presentacion.html` (14 diapositivas, solo la red final). La versión larga, con la comparación entre redes, está en `informe/presentacion_completa.html` (20 diapositivas). Sus demostraciones en vivo usan este laboratorio.

**Construcción:** `informe/construccion.html` (8 diapositivas) resume cómo se construyó la red.

En el celular, ambas presentaciones se leen hacia abajo e incluyen las notas para estudiar.

**Guía de uso:** `informe/guia_de_uso.html` explica cómo encender el laboratorio, mostrar el mapa y demostrar cada cualidad.

**Guía de estudio:** `informe/guia_de_estudio.html` explica cada elemento de la red, con el recorrido de un paquete por el túnel.

## Encender y apagar

En Git Bash, con Docker Desktop abierto y desde esta carpeta:

```bash
bash clab.sh deploy -t topologies/andes2.clab.yml              # encender (unos 20 s, más 30 s hasta estar listo)
bash clab.sh destroy -t topologies/andes2.clab.yml --cleanup   # apagar
```

Los contenedores se llaman `clab-andes2-*`. La subred y los puertos son distintos a los del original:

| Servicio | v2 | Original |
|---|---|---|
| Grafana (admin / andes) | http://localhost:3001 | 3000 |
| Prometheus | http://localhost:9091 | 9090 |
| API netops | http://localhost:8010/docs | 8000 |
| Controlador SD-WAN | http://localhost:8011/docs | no existe |

## Cómo funciona cada tema

### 1. EtherChannel
Dos cables entre los switches de Lima se comportan como un solo enlace (`po1`). El protocolo **LACP (802.3ad)** agrupa los cables y vigila que ambos funcionen.

- Si un cable se corta, el otro sigue llevando el tráfico.
- Si un cable parece conectado pero no pasa datos, LACP lo descubre porque deja de recibir sus mensajes (uno por segundo; lo retira a los 3 s).
- Cada conversación usa un solo cable. Dos cables dan más capacidad total, no más velocidad por conversación.

### 2. QoS
1. **Marcar:** el router pone una marca DSCP a cada paquete al entrar por la LAN. No confía en la marca que traiga el equipo.
2. **Conservar la marca:** el túnel la copia a la cabecera exterior (`tos inherit`). Así se puede clasificar el tráfico aunque vaya cifrado.
3. **Encolar:** en la salida WAN, HTB reparte el ancho de banda y fq_codel evita que una conexión acapare la cola.

| Clase | Marca | Garantizado | Máximo | Prioridad |
|---|---|---|---|---|
| control (OSPF, BFD, BGP, IKE) | CS6 | 10 % | 30 % | 1.ª |
| app-guias | AF31 | 40 % | 95 % | 2.ª |
| resto | sin marca | 40 % | 100 % | 3.ª |
| invitados | CS1 | 10 % | 100 % | 4.ª |

El ancho de banda contratado es un supuesto: 100 Mbps en Lima y 50 Mbps en las demás sedes (`WAN_MBIT` en `scripts/generate.py`).

### 3. SD-WAN
El controlador del NOC mide cada túnel de Arequipa y Juliaca, las dos sedes con doble ISP. Usa pings con la misma marca que app-guias.

- **SLA:** RTT hasta 100 ms, jitter hasta 30 ms y pérdida hasta 5 %.
- **Desvía** si el túnel principal incumple 2 mediciones seguidas y el alterno cumple.
- **Regresa** tras 5 mediciones buenas seguidas, para no ir y venir.
- **Reparto de tareas:** BFD atiende los enlaces caídos; SD-WAN, los enlaces lentos.
- Si el controlador se apaga, la red sigue funcionando con la última ruta elegida.

## Pruebas

```bash
python tests/run_tests.py andes PR-14    # QoS          (~50 s)
python tests/run_tests.py andes PR-15    # EtherChannel (~70 s)
python tests/run_tests.py andes PR-16    # SD-WAN       (~75 s)
python tests/run_tests.py andes          # las 16
```

Los resultados quedan en `results/andes/<fecha>/`.

## Resultados medidos (24-dic-2026)

| Prueba | Indicador | Sin la mejora | Con la mejora |
|---|---|---|---|
| PR-14 QoS | Respuesta de app-guias con el enlace lleno (mediana) | 353,6 ms | 11,9 ms |
| PR-14 QoS | Pérdida de paquetes | 0,8 % | 0,0 % |
| PR-14 QoS | Velocidad de los invitados | 47,5 Mbps | 47,4 Mbps |
| PR-15 EtherChannel | Corte al desconectar un cable | sin servicio mientras dure la falla* | 0,0 s |
| PR-15 EtherChannel | Corte si un cable falla sin apagarse | sin servicio mientras dure la falla* | 3,0 s |
| PR-16 SD-WAN | Respuesta de app-guias con el ISP-A lento (mediana) | 473,7 ms | 12,0 ms |
| PR-16 SD-WAN | Tiempo en cambiar de ISP | no cambia | 4,9 s |

\* Se comprobó desconectando los dos cables a la vez, que equivale a tener un solo enlace y perderlo.

Son mediciones de una sola corrida; al repetirlas varían un poco.

### Las 13 pruebas originales, repetidas en esta copia

| ID | Resultado | Veredicto |
|---|---|---|
| PR-01 | dato sensible visible en el ISP: NO; paquetes ESP=482, GRE en claro=0 | CUMPLE |
| PR-02 | 12 SA IKE establecidas; IKE=['AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384']; ESP=['AES_GCM_16-256']; T2 se restablecio en 2.45 s | CUMPLE |
| PR-03 | TCP 90.7 Mbps (retransmisiones 93); UDP 20 Mbps: jitter 0.095 ms, perdida 0.01 % | MEDIDO |
| PR-04 | corte maximo 1.6 s, perdidos 16/160 | CUMPLE |
| PR-05 | con BFD: corte 0.7 s; sin BFD (solo OSPF dead-interval 40 s): corte 37.1 s; retorno a T2 tras reparar: 0.4 s | CUMPLE |
| PR-06 | Internet HQ (conexiones nuevas): corte 1.01 s / sesion ya abierta (NAT): 14.7 s / Arequipa->app: 0.8 s / Cusco->app: 21.1 s | CUMPLE |
| PR-07 | corte 16.2 s de 10 s de falla | CONTRASTE |
| PR-08 | detectadas 5/5; MTTD promedio 22.0 s | CUMPLE |
| PR-09 | cumplimiento 100.0 % (100/100); violaciones: 0 | CUMPLE |
| PR-10 | 0 servicios abiertos visibles: [] | CUMPLE |
| PR-11 | IPv4 30/30, IPv6 30/30; resumenes en R-CD: {'10.10.32.0/19': True, '10.10.64.0/19': True, 'fd00:acd:0:1000::/52': True, 'fd00:acd:0:2000::/52': True}; especificas ocultas: True | CUMPLE |
| PR-12 | normal RTT 0.227 ms / jitter 0.44 ms; degradada RTT 83.87 ms (mdev 22.321) / jitter 25.08 ms / perdida 1.36 % | MEDIDO |
| PR-13 | HTTP [200]; ruta por T3 (gre3): True; perdidos 0; vuelta a T2 tras undrain: 0.4 s (un extremo: 0.4 s) | CUMPLE |

- **PR-03:** la velocidad baja de unos 808 a unos 91 Mbps porque ahora QoS aplica el límite contratado de Lima (100 Mbps). No es una pérdida de rendimiento.
- **PR-05 sin BFD:** una corrida anterior dio 0,0 s y no es válida: el corte ocurrió cuando el tráfico aún estaba en el túnel de respaldo. Se corrigió la espera de la prueba y se repitió.

## Demostración en vivo

Escribe primero esto en Git Bash, para que no altere las rutas de Linux:

```bash
export MSYS_NO_PATHCONV=1
```

### EtherChannel
```bash
# ventana 1: usuario de Lima usando app-guias
docker exec clab-andes2-pc-hq-ops ping 10.10.5.10
# ventana 2: cortar un cable, ver el estado y repararlo
docker exec clab-andes2-sw-hq ip link set eth3 down
docker exec clab-andes2-sw-hq grep -E "Number of ports|Slave Interface|MII Status" /proc/net/bonding/po1
docker exec clab-andes2-sw-hq ip link set eth3 up
```

### QoS
```bash
docker exec -d clab-andes2-inet iperf3 -s
# ventana 1: usuario de Arequipa (mira el valor "time=")
docker exec clab-andes2-pc-aqp-ops ping 10.10.5.10
# ventana 2: quitar QoS, saturar con invitados y volver a activar QoS a mitad de la carga
curl -X POST "http://localhost:8011/sdwan/modo?activar=false"
docker exec clab-andes2-r-aqp bash /etc/andes/qos.sh off
docker exec -d clab-andes2-pc-aqp-inv iperf3 -c 192.0.2.18 -P 8 -t 60
docker exec clab-andes2-r-aqp bash /etc/andes/qos.sh on      # la latencia baja al instante
curl -X POST "http://localhost:8011/sdwan/modo?activar=true"
```
Se pausa SD-WAN para mostrar solo QoS: sin QoS, el controlador vería el enlace lento y podría cambiar de ISP.

### SD-WAN
```bash
# ventana 1: usuario de Arequipa
docker exec clab-andes2-pc-aqp-ops ping 10.10.5.10
# ventana 2: volver lento el ISP-A, ver la decisión y repararlo
docker exec clab-andes2-isp-a tc qdisc replace dev eth3 root netem delay 150ms
curl http://localhost:8011/sdwan/eventos
docker exec clab-andes2-isp-a tc qdisc del dev eth3 root
```

En Grafana, los paneles de SD-WAN y QoS están al final del tablero.

## Límites

- **SD-WAN básico:** elige un túnel por sede, no uno por aplicación. No es Cisco SD-WAN (vManage, vSmart, vBond): aplica la misma idea de un control central separado del reenvío.
- **QoS solo de salida:** cada router ordena lo que envía. Si los invitados de una agencia **descargan** mucho, la cola se forma en el ISP y esta configuración no la controla.
- **Internet de los invitados:** sale siempre por el ISP-A mientras esté disponible; SD-WAN solo mueve el tráfico entre sedes.
- **`sw-hq` sigue siendo un punto único de falla.** EtherChannel protege los cables, no el switch. Los servidores están conectados a él.
- **Internet de los usuarios de Lima sin ISP-A:** las PC no logran abrir conexiones TCP hasta que se repara, porque la respuesta entra por R-HQ2 y el firewall de R-HQ1 descarta el resto por inválido. PR-06 mide desde el NOC, que no sufre este defecto.
- **EtherChannel sin alerta propia:** si cae un cable, el servicio sigue y el NOC no recibe aviso.
- **Los enlaces son virtuales:** los tiempos sirven para comparar con y sin cada mejora, no para predecir los de equipos reales.
- **SD-WAN se pausa** en PR-05, PR-08, PR-12 y PR-14, para medir lo mismo que en la versión original.
