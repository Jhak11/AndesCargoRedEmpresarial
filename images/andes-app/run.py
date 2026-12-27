"""Lanzador dual-stack: un socket IPv4 (0.0.0.0) y otro IPv6 (::, IPV6_V6ONLY) en el puerto 8080."""
import asyncio
import socket

import uvicorn

PORT = 8080


def sock(family, addr):
    s = socket.socket(family, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if family == socket.AF_INET6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    s.bind((addr, PORT))
    s.listen(512)
    s.setblocking(False)
    return s


if __name__ == "__main__":
    server = uvicorn.Server(uvicorn.Config("app:app", log_level="info"))
    asyncio.run(server.serve(sockets=[sock(socket.AF_INET, "0.0.0.0"), sock(socket.AF_INET6, "::")]))
