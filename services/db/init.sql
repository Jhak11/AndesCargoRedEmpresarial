-- ANDES CARGO - base de datos de guias (VLAN 50 SERVIDORES, 10.10.5.20)
-- Usuarios con minimo privilegio:
--   app      : lectura/escritura, usado por app-guias
--   auditor  : SOLO LECTURA, usado por el personal ADMIN (matriz de accesos P4)
CREATE TABLE guias (
    codigo        varchar(16) PRIMARY KEY,
    origen        varchar(8)  NOT NULL,
    destino       varchar(8)  NOT NULL,
    remitente     text        NOT NULL,
    destinatario  text        NOT NULL,
    peso_kg       numeric(8,2) NOT NULL,
    estado        varchar(24) NOT NULL,
    ip_origen     inet,
    creado        timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE eventos (
    id      bigserial PRIMARY KEY,
    codigo  varchar(16) REFERENCES guias(codigo),
    estado  varchar(24) NOT NULL,
    sede    varchar(8)  NOT NULL,
    ts      timestamptz NOT NULL DEFAULT now()
);

CREATE USER app WITH PASSWORD 'app_lab';
GRANT SELECT, INSERT, UPDATE ON guias, eventos TO app;
GRANT USAGE ON SEQUENCE eventos_id_seq TO app;

CREATE USER auditor WITH PASSWORD 'auditor_lab';
GRANT SELECT ON guias, eventos TO auditor;

INSERT INTO guias VALUES
 ('AC-00000001','LIM','AQP','Textiles Andinos SAC','Maria Quispe',12.5,'EN_TRANSITO','10.10.1.10', now() - interval '1 day'),
 ('AC-00000002','JUL','LIM','Cooperativa Lanera','Jose Mamani',4.2,'REGISTRADO','10.10.66.10', now() - interval '3 hour'),
 ('AC-00000003','CUS','JUL','Artesanias del Sur','Ana Condori',1.8,'ENTREGADO','10.10.82.10', now() - interval '2 day');
INSERT INTO eventos(codigo, estado, sede) VALUES
 ('AC-00000001','REGISTRADO','LIM'),('AC-00000001','EN_TRANSITO','CD'),
 ('AC-00000002','REGISTRADO','JUL'),
 ('AC-00000003','REGISTRADO','CUS'),('AC-00000003','ENTREGADO','JUL');
