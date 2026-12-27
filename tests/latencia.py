"""Tiempo de respuesta HTTP: una conexion nueva cada <intervalo> s durante <seg> s.
Uso: python3 latencia.py <seg> <intervalo> <host> <puerto> <ruta>   Imprime "<epoch> <ms>|FAIL" por intento."""
import http.client
import sys
import time

seg, inter, host, port, path = float(sys.argv[1]), float(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5]
fin = time.time() + seg
while time.time() < fin:
    t = time.time()
    try:
        c = http.client.HTTPConnection(host, port, timeout=2)
        c.request("GET", path)
        ok = c.getresponse().read() is not None
        c.close()
        print(f"{t:.3f} {(time.time() - t) * 1000:.2f}", flush=True)
    except Exception:
        print(f"{t:.3f} FAIL", flush=True)
    time.sleep(max(0.0, inter - (time.time() - t)))
