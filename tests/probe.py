"""Sonda de disponibilidad: ejecuta un comando (conexion nueva) cada <intervalo> s durante <seg> s.
Uso dentro de un contenedor:  python3 probe.py <seg> <intervalo> <comando...>
Imprime una linea por intento: "<epoch> OK|FAIL"."""
import subprocess
import sys
import time

seg, intervalo, cmd = float(sys.argv[1]), float(sys.argv[2]), sys.argv[3:]
fin = time.time() + seg
while time.time() < fin:
    t = time.time()
    ok = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    print(f"{t:.3f} {'OK' if ok else 'FAIL'}", flush=True)
    time.sleep(max(0.0, intervalo - (time.time() - t)))
