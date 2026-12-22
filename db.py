"""Base de datos SQLite: un solo archivo (finanzas.db) con todo."""
import json
import logging
import sqlite3
from datetime import date

import datos_iniciales

ESQUEMA = """
CREATE TABLE IF NOT EXISTS movimientos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha         TEXT NOT NULL,              -- 'YYYY-MM-DD HH:MM:SS' hora Colombia
    tipo          TEXT NOT NULL,              -- gasto | ingreso | pago | cargo
    monto         INTEGER NOT NULL,
    categoria     TEXT,
    descripcion   TEXT DEFAULT '',
    usuario_id    INTEGER,
    usuario       TEXT,
    obligacion_id INTEGER,
    antojo        INTEGER DEFAULT 0,
    pequeno       INTEGER DEFAULT 0,
    lote          TEXT,                       -- agrupa pagos repartidos
    persona       TEXT                        -- préstamos: clave de la persona
);
CREATE INDEX IF NOT EXISTS idx_mov_fecha ON movimientos(fecha);

CREATE TABLE IF NOT EXISTS obligaciones (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre        TEXT NOT NULL,
    alias         TEXT NOT NULL UNIQUE,
    grupo         TEXT NOT NULL,
    tipo          TEXT NOT NULL,              -- deuda | recurrente
    categoria     TEXT NOT NULL,
    saldo         INTEGER,                    -- NULL para recurrentes
    saldo_inicial INTEGER,
    cuota         INTEGER NOT NULL,
    frecuencia    TEXT NOT NULL,              -- mensual | semanal
    dia           INTEGER NOT NULL,
    orden         INTEGER DEFAULT 0,
    activa        INTEGER DEFAULT 1,
    creada        TEXT
);

CREATE TABLE IF NOT EXISTS palabras (
    palabra   TEXT PRIMARY KEY,
    categoria TEXT,
    antojo    INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS personas (
    clave  TEXT PRIMARY KEY,               -- nombre normalizado (sin tildes, minúsculas)
    nombre TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT
);
"""


def conectar(ruta: str) -> sqlite3.Connection:
    con = sqlite3.connect(ruta, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(ESQUEMA)
    _migrar(con)
    if not obtener_ajuste(con, "creada"):
        _sembrar(con)
    else:
        for c in sincronizar_datos_iniciales(con):
            logging.getLogger("finanzas").info("datos_iniciales.py → %s", c)
    return con


def _migrar(con: sqlite3.Connection) -> None:
    """Agrega columnas nuevas a bases de datos creadas con versiones anteriores."""
    columnas = {r["name"] for r in con.execute("PRAGMA table_info(movimientos)")}
    if "persona" not in columnas:
        con.execute("ALTER TABLE movimientos ADD COLUMN persona TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS idx_mov_persona ON movimientos(persona)")
    con.commit()


CAMPOS_SINCRONIZABLES = ("nombre", "grupo", "tipo", "categoria", "saldo", "cuota",
                         "frecuencia", "dia", "orden")


def _insertar(con, o, hoy: date):
    con.execute(
        """INSERT OR IGNORE INTO obligaciones
           (nombre, alias, grupo, tipo, categoria, saldo, saldo_inicial, cuota,
            frecuencia, dia, orden, creada)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (o["nombre"], o["alias"], o["grupo"], o["tipo"], o["categoria"],
         o["saldo"], o["saldo"], o["cuota"], o["frecuencia"], o["dia"],
         o.get("orden", 0), hoy.isoformat()),
    )


def _guardar_foto(con, o):
    """Recuerda cómo estaba cada obligación en datos_iniciales.py la última vez."""
    guardar_ajuste(con, f"semilla_{o['alias']}",
                   json.dumps({c: o.get(c, 0 if c == "orden" else None)
                               for c in CAMPOS_SINCRONIZABLES}))


def _sembrar(con: sqlite3.Connection, hoy: date | None = None) -> None:
    hoy = hoy or date.today()
    for o in datos_iniciales.OBLIGACIONES:
        _insertar(con, o, hoy)
        _guardar_foto(con, o)
    guardar_ajuste(con, "creada", hoy.isoformat())
    con.commit()


def sincronizar_datos_iniciales(con: sqlite3.Connection, hoy: date | None = None) -> list[str]:
    """Aplica a la base de datos lo que se haya editado en datos_iniciales.py.

    Solo cambia los campos que ustedes modificaron en el archivo desde la última
    vez que arrancó el bot; lo que cambien con /editar o los pagos registrados
    no se pisa mientras no vuelvan a tocar ese mismo campo en el archivo.
    """
    hoy = hoy or date.today()
    cambios = []
    for o in datos_iniciales.OBLIGACIONES:
        fila = con.execute("SELECT * FROM obligaciones WHERE alias=?", (o["alias"],)).fetchone()
        if not fila:
            _insertar(con, o, hoy)
            _guardar_foto(con, o)
            cambios.append(f"Nueva obligación: {o['nombre']}")
            continue
        foto_txt = obtener_ajuste(con, f"semilla_{o['alias']}")
        if foto_txt:
            antes = json.loads(foto_txt)
        else:
            # Base creada antes de existir esta función: comparar con lo sembrado.
            antes = {c: fila[c] for c in CAMPOS_SINCRONIZABLES}
            antes["saldo"] = fila["saldo_inicial"]
        for campo in CAMPOS_SINCRONIZABLES:
            nuevo = o.get(campo, 0 if campo == "orden" else None)
            if nuevo == antes.get(campo) or nuevo == fila[campo]:
                continue
            if campo == "saldo":
                # El saldo nuevo es lo que deben hoy; el inicial se conserva
                # (o sube) para que la barra de progreso tenga sentido.
                con.execute("UPDATE obligaciones SET saldo=?, activa=1, "
                            "saldo_inicial=MAX(COALESCE(saldo_inicial,0), ?) WHERE id=?",
                            (nuevo, nuevo or 0, fila["id"]))
            else:
                con.execute(f"UPDATE obligaciones SET {campo}=? WHERE id=?", (nuevo, fila["id"]))
            cambios.append(f"{o['nombre']}: {campo} {fila[campo]} → {nuevo}")
        _guardar_foto(con, o)
    con.commit()
    return cambios


def obtener_ajuste(con, clave, defecto=None):
    fila = con.execute("SELECT valor FROM ajustes WHERE clave=?", (clave,)).fetchone()
    return fila["valor"] if fila else defecto


def guardar_ajuste(con, clave, valor):
    con.execute(
        "INSERT INTO ajustes(clave, valor) VALUES(?,?) "
        "ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (clave, str(valor)),
    )
    con.commit()


def respaldar(con: sqlite3.Connection, destino: str) -> str:
    """Copia consistente de la base de datos (segura aunque el bot esté escribiendo)."""
    copia = sqlite3.connect(destino)
    with copia:
        con.backup(copia)
    copia.close()
    return destino
