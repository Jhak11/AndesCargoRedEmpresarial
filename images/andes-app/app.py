"""
ANDES CARGO - app-guias
Servicio minimo de registro y consulta de guias de remision (encomiendas).
Representa el sistema central que usan las agencias y el centro de distribucion.

Endpoints:
  GET  /health                 estado del servicio y de la BD (usado por el monitoreo)
  POST /guias                  registrar guia  {"origen","destino","remitente","destinatario","peso_kg"}
  GET  /guias/{codigo}         consultar guia
  POST /guias/{codigo}/estado  actualizar estado {"estado","sede"}
  GET  /guias?limite=20        ultimas guias
"""
import os
import random
import string
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

DB_DSN = os.getenv("DB_DSN", "host=10.10.5.20 dbname=andes user=app password=app_lab connect_timeout=3")
ESTADOS = {"REGISTRADO", "EN_ALMACEN", "EN_TRANSITO", "EN_AGENCIA_DESTINO", "ENTREGADO"}

app = FastAPI(title="ANDES CARGO - app-guias", version="1.0")


def db():
    return psycopg.connect(DB_DSN, autocommit=True)


class GuiaIn(BaseModel):
    origen: str = Field(examples=["AQP"])
    destino: str = Field(examples=["JUL"])
    remitente: str
    destinatario: str
    peso_kg: float = Field(gt=0)


class EstadoIn(BaseModel):
    estado: str
    sede: str


def cliente(request: Request) -> str:
    return request.client.host if request.client else "?"


@app.get("/health")
def health():
    try:
        with db() as c:
            c.execute("SELECT 1")
        return {"status": "ok", "db": "ok", "ts": datetime.now(timezone.utc).isoformat()}
    except Exception as e:  # la BD caida debe reflejarse en el monitoreo
        raise HTTPException(status_code=503, detail=f"db error: {e.__class__.__name__}")


@app.post("/guias", status_code=201)
def registrar(g: GuiaIn, request: Request):
    codigo = "AC-" + "".join(random.choices(string.digits, k=8))
    with db() as c:
        c.execute(
            "INSERT INTO guias(codigo, origen, destino, remitente, destinatario, peso_kg, estado, ip_origen)"
            " VALUES (%s,%s,%s,%s,%s,%s,'REGISTRADO',%s)",
            (codigo, g.origen.upper(), g.destino.upper(), g.remitente, g.destinatario, g.peso_kg, cliente(request)),
        )
        c.execute("INSERT INTO eventos(codigo, estado, sede) VALUES (%s,'REGISTRADO',%s)", (codigo, g.origen.upper()))
    return {"codigo": codigo, "estado": "REGISTRADO"}


@app.get("/guias/{codigo}")
def consultar(codigo: str):
    with db() as c:
        row = c.execute(
            "SELECT codigo, origen, destino, remitente, destinatario, peso_kg, estado, creado FROM guias WHERE codigo=%s",
            (codigo,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "guia no encontrada")
        ev = c.execute("SELECT estado, sede, ts FROM eventos WHERE codigo=%s ORDER BY ts", (codigo,)).fetchall()
    keys = ["codigo", "origen", "destino", "remitente", "destinatario", "peso_kg", "estado", "creado"]
    out = dict(zip(keys, row))
    out["historial"] = [{"estado": e[0], "sede": e[1], "ts": e[2]} for e in ev]
    return out


@app.post("/guias/{codigo}/estado")
def actualizar(codigo: str, e: EstadoIn):
    if e.estado not in ESTADOS:
        raise HTTPException(422, f"estado invalido; use {sorted(ESTADOS)}")
    with db() as c:
        n = c.execute("UPDATE guias SET estado=%s WHERE codigo=%s", (e.estado, codigo)).rowcount
        if not n:
            raise HTTPException(404, "guia no encontrada")
        c.execute("INSERT INTO eventos(codigo, estado, sede) VALUES (%s,%s,%s)", (codigo, e.estado, e.sede.upper()))
    return {"codigo": codigo, "estado": e.estado}


@app.get("/guias")
def listar(limite: int = 20):
    with db() as c:
        rows = c.execute(
            "SELECT codigo, origen, destino, estado, creado FROM guias ORDER BY creado DESC LIMIT %s", (limite,)
        ).fetchall()
    return [dict(zip(["codigo", "origen", "destino", "estado", "creado"], r)) for r in rows]
