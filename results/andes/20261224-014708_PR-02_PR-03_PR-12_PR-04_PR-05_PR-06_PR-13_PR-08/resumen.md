# Resultados de pruebas - perfil `andes`

Ejecucion: 2026-12-24T06:54:32.697+00:00

| ID | Problema | Prueba | Resultado medido | Veredicto |
|---|---|---|---|---|
| PR-02 | P1 | Estado de las SA IPsec y tiempo de restablecimiento del tunel | 12 SA IKE establecidas; IKE=['AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384']; ESP=['AES_GCM_16-256']; T2 se restablecio en 2.45 s | **CUMPLE** |
| PR-03 | P1 | Rendimiento: throughput HQ -> Arequipa (overhead del cifrado) | TCP 90.7 Mbps (retransmisiones 93); UDP 20 Mbps: jitter 0.095 ms, perdida 0.01 % | **MEDIDO** |
| PR-04 | P2 | Falla del gateway de la sede central (R-HQ1) | corte maximo 1.6 s, perdidos 16/160 | **CUMPLE** |
| PR-05 | P2 | Falla del enlace ISP-A en Arequipa: conmutacion al tunel de respaldo (con y sin BFD) | con BFD: corte 0.8 s; sin BFD (solo OSPF dead-interval 40 s): corte 0.0 s; retorno a T2 tras reparar: 0.4 s | **CUMPLE** |
| PR-06 | P2 | Falla del ISP-A en la sede central (BGP + tuneles) | Internet HQ (conexiones nuevas): corte 1.01 s / sesion ya abierta (NAT): 14.7 s / Arequipa->app: 0.8 s / Cusco->app: 21.1 s | **CUMPLE** |
| PR-08 | P3 | Deteccion automatica de fallas: MTTD y MTTR | detectadas 5/5; MTTD promedio 22.0 s | **CUMPLE** |
| PR-12 | Base | Calidad de transmision con WAN degradada (netem 80 +/- 20 ms, 1 % perdida) | normal RTT 0.227 ms / jitter 0.44 ms; degradada RTT 83.87 ms (mdev 22.321) / jitter 25.08 ms / perdida 1.36 % | **MEDIDO** |
| PR-13 | Automatizacion | netops-api: consultas y drenado de un tunel sin corte | HTTP [200]; ruta por T3 (gre3): True; perdidos 0; vuelta a T2 tras undrain: 0.4 s (un extremo: 0.4 s) | **CUMPLE** |
