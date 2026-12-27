# Red empresarial ANDES CARGO

Laboratorio de red para una empresa de transporte ficticia con cinco sedes en Perú. Conecta las agencias con los sistemas de Lima de forma segura, y sigue funcionando cuando falla un equipo o un proveedor de Internet.

Toda la red corre en Docker: 40 contenedores creados con Containerlab a partir de un solo archivo, `scripts/generate.py`.

## La red

| Sede | Routers | Proveedores de Internet |
|---|---|---|
| Lima (central) | 2 | ISP-A e ISP-B |
| Callao | 1 | ISP-A |
| Arequipa | 1 | ISP-A e ISP-B |
| Juliaca | 1 | ISP-A e ISP-B |
| Cusco | 1 | ISP-A (sin respaldo, para comparar) |

Cada sede separa a sus usuarios en tres VLAN: administración, operaciones e invitados. En Lima están además la aplicación de guías, la base de datos y el centro de monitoreo (NOC).

## Qué resuelve

| Necesidad | Tecnologías |
|---|---|
| Unir las sedes sin que el proveedor lea los datos | Túneles GRE cifrados con IPsec (IKEv2) |
| Encontrar el mejor camino | OSPF entre sedes y BGP con los proveedores, en IPv4 e IPv6 |
| Seguir funcionando ante fallas | VRRP, BFD, doble proveedor y EtherChannel (LACP) |
| Evitar un proveedor lento | SD-WAN básico: elige el túnel según latencia, jitter y pérdida |
| Dar prioridad a la aplicación | QoS |
| Controlar quién accede a qué | VLAN y firewall nftables |
| Vigilar y administrar | Prometheus, Grafana, Alertmanager y una API propia |

## Cómo usarlo

Necesitas Docker Desktop, Git Bash y Python 3. Ejecuta todo desde esta carpeta.

**Solo la primera vez**, crea las imágenes, las llaves y las configuraciones:

```bash
bash scripts/images.sh build
bash scripts/bootstrap.sh
```

**Encender y apagar:**

```bash
bash clab.sh deploy -t topologies/andes2.clab.yml
bash clab.sh destroy -t topologies/andes2.clab.yml --cleanup
```

Espera unos 30 segundos después de encender. Luego puedes abrir:

- Grafana: http://localhost:3001 (usuario `admin`, contraseña `andes`)
- Prometheus: http://localhost:9091
- API de red: http://localhost:8010/docs
- Controlador SD-WAN: http://localhost:8011/docs

## Pruebas

```bash
python tests/run_tests.py andes          # las 16 pruebas
python tests/run_tests.py andes PR-05    # solo una
```

De las 16 pruebas, 13 cumplen lo esperado, 2 solo miden rendimiento y 1 muestra qué pasa en Cusco sin respaldo. Algunos resultados:

| Situación | Resultado |
|---|---|
| Captura del tráfico en el proveedor | Solo se ven datos cifrados |
| Falla el router principal de Lima | 1,6 s de corte |
| Falla el proveedor principal de Arequipa | 0,7 s de corte |
| Se corta un cable entre los switches de Lima | Sin corte |
| Invitados saturan el enlace de Arequipa | La aplicación responde en 12 ms (354 ms sin QoS) |
| El proveedor principal se vuelve lento | Cambia de proveedor en 4,9 s |
| Accesos entre usuarios y servicios | 100 de 100 según la política |

Son mediciones del 24-dic-2026 en enlaces virtuales: sirven para comparar, no para predecir los tiempos de equipos reales. Las evidencias están en `results/andes/`.

## Carpetas

| Carpeta | Contenido |
|---|---|
| `scripts/` | Generador de la red y preparación inicial |
| `topologies/` y `configs/` | Topología y configuración de cada equipo (generadas) |
| `images/` y `services/` | Imágenes Docker, base de datos y controlador SD-WAN |
| `monitoring/` | Prometheus, Grafana y alertas |
| `tests/` y `results/` | Pruebas y evidencias |
| `informe/` | Presentaciones y guías en HTML |

Para demostraciones paso a paso, abre `informe/guia_de_uso.html`. Para entender cada tecnología, `informe/guia_de_estudio.html`.

## Límites conocidos

- Callao y Cusco tienen un solo proveedor: si falla, quedan aisladas.
- El switch principal de Lima (`sw-hq`) no tiene reemplazo.
- Si cae ISP-A, las PC de Lima no logran abrir conexiones TCP a Internet hasta que se repare.
- Las llaves y contraseñas son solo para laboratorio.
