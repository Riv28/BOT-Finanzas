"""Lógica del bot, independiente de Telegram (para poder probarla).

Todas las funciones reciben `ahora` (datetime en hora de Colombia, sin tzinfo)
para que las pruebas puedan simular cualquier fecha.
"""
from __future__ import annotations

import calendar
import math
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import config
import db

# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
PALABRAS_VACIAS = {"en", "de", "la", "el", "los", "las", "un", "una", "para", "por",
                   "con", "y", "a", "al", "del", "gaste", "gastamos", "compre",
                   "compramos", "pague", "pagamos", "pago", "se", "me", "nos", "mi"}


def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def palabras(texto: str) -> list[str]:
    return re.findall(r"[a-z0-9ñ]+", normalizar(texto))


def pesos(n: float) -> str:
    signo = "-" if n < 0 else ""
    return f"{signo}${abs(int(round(n))):,}".replace(",", ".")


def md(texto) -> str:
    """Escapa texto escrito por ustedes para que no rompa el formato de Telegram."""
    return re.sub(r"([_*`\[])", r"\\\1", str(texto or ""))


def fecha_corta(d: date) -> str:
    return f"{DIAS_SEMANA[d.weekday()][:3]} {d.day} {MESES[d.month - 1]}"


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def ahora_local() -> datetime:
    return datetime.now(config.ZONA).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Lectura de mensajes
# ---------------------------------------------------------------------------

_RE_MONTO = re.compile(
    r"(?<![\w])\+?\$?\s*(\d[\d.,']*)\s*(k|mil|lucas?|m|millon|millones|palos?)?(?![a-z0-9])",
    re.IGNORECASE,
)
_MULT = {"k": 1_000, "mil": 1_000, "luca": 1_000, "lucas": 1_000,
         "m": 1_000_000, "millon": 1_000_000, "millones": 1_000_000,
         "palo": 1_000_000, "palos": 1_000_000}

# Frases que indican que entró plata. Se comparan por palabras completas
# (así "centro" no se confunde con "entro").
PALABRAS_INGRESO = (
    "ingreso", "ingresaron", "entro", "entraron", "llego", "llegaron",
    "recibi", "recibimos", "recibio", "recibido", "me pagaron", "nos pagaron",
    "le pagaron", "pagaron", "cobre", "cobramos", "consignaron", "me consignaron",
    "transfirieron", "me transfirieron", "nos transfirieron", "giraron", "gane",
    "ganamos", "gano", "abonaron", "devolvieron", "sueldo", "salario", "quincena",
    "nomina", "propina", "propinas",
)
# Palabras que se quitan de la descripción de un ingreso.
_SUSTANTIVOS_INGRESO = {"sueldo", "salario", "quincena", "nomina", "propina", "propinas"}
_RELLENO_INGRESO = {w for frase in PALABRAS_INGRESO for w in frase.split()} - _SUSTANTIVOS_INGRESO | {
    "hoy", "ayer", "me", "nos", "le", "de", "del", "un", "una", "por", "en", "el", "la"}


def es_ingreso(texto: str) -> bool:
    if texto.strip().startswith("+"):
        return True
    frase = " " + " ".join(palabras(texto)) + " "
    return any(f" {p} " in frase for p in PALABRAS_INGRESO)


def descripcion_ingreso(pal: list[str]) -> str:
    return " ".join(w for w in pal if w not in _RELLENO_INGRESO)


def extraer_monto(texto: str) -> tuple[int | None, str]:
    """Devuelve (monto, texto_sin_monto). Entiende 8000, 8.000, 8k, 8 mil,
    1'180.000, 1.2M, 2 palos, 5 lucas."""
    t = normalizar(texto)
    for m in _RE_MONTO.finditer(t):
        numero, sufijo = m.group(1).rstrip(".,'"), (m.group(2) or "").lower()
        try:
            if sufijo:
                valor = float(numero.replace("'", "").replace(",", ".")) * _MULT[sufijo]
            else:
                valor = float(re.sub(r"[.,']", "", numero))
        except ValueError:
            continue
        resto = (t[: m.start()] + " " + t[m.end():]).strip()
        return int(round(valor)), re.sub(r"\s+", " ", resto)
    return None, t.strip()


@dataclass
class Intencion:
    tipo: str                 # gasto | ingreso | pago | prestamo | nada
    monto: int | None = None
    descripcion: str = ""
    grupo: str | None = None  # para pagos
    alias: str | None = None
    persona: str | None = None    # para préstamos (clave normalizada)
    subtipo: str | None = None    # prestamo_dado | prestamo_cobrado | prestamo_recibido | prestamo_devuelto
    todo: bool = False            # "Juan pagó todo"
    nombre_mostrar: str | None = None   # "Tía Rosa" (con tildes, para mostrar)


# ---------------------------------------------------------------------------
# Préstamos con personas (sin fecha de pago)
# ---------------------------------------------------------------------------
# Saldo de cada persona: positivo = les debe a ustedes; negativo = ustedes le deben.
TIPOS_PRESTAMO = {
    # tipo                efecto en saldo de la persona, efecto en plata disponible
    "prestamo_dado":     (+1, -1),   # presté 50k a Juan
    "prestamo_cobrado":  (-1, +1),   # Juan devolvió 20k
    "prestamo_recibido": (-1, +1),   # Juan me prestó 20k
    "prestamo_devuelto": (+1, -1),   # le devolví 20k a Juan
}
ETIQUETA_PRESTAMO = {
    "prestamo_dado": "Préstamo a", "prestamo_cobrado": "Devolvió",
    "prestamo_recibido": "Nos prestó", "prestamo_devuelto": "Le devolvimos a",
}
_V_RECIBIDO = {"presto", "prestaron", "prestado", "prestada"}         # me prestó / pedí prestado
_V_DADO = {"preste", "prestamos", "prestamo", "prestar", "presta", "prestale"}
_V_DEVOLVIO = {"devolvio", "devolvieron", "regreso", "regresaron"}  # nos devolvió
_V_DEVOLVI = {"devolvi", "devolvimos", "regrese", "regresamos"}     # le devolví
_V_PAGO_EL = {"pago", "pagaron", "abono", "abonaron", "cancelo", "cancelaron"}
_V_PAGO_YO = {"pague", "pagamos", "abone", "abonamos", "cancele", "cancelamos"}
_VERBOS_PRESTAMO = _V_RECIBIDO | _V_DADO | _V_DEVOLVIO | _V_DEVOLVI | _V_PAGO_EL | _V_PAGO_YO | {
    "pedi", "pedimos"}
_RELLENO_PRESTAMO = {"le", "les", "me", "nos", "a", "al", "de", "del", "mas", "otra", "otros",
                     "vez", "plata", "dinero", "hoy", "ayer", "lo", "que", "y", "el", "la",
                     "un", "una", "se", "ya", "yo", "mi", "su", "ahora", "todo", "toda",
                     "completo", "completa", "deuda", "parte", "pesos"}
_CORTE_NOTA = {"para", "por", "pa", "porque"}


def personas(con) -> dict[str, str]:
    return {r["clave"]: r["nombre"] for r in con.execute("SELECT clave, nombre FROM personas")}


def saldo_persona(con, clave: str) -> int:
    total = 0
    for f in con.execute("SELECT tipo, monto FROM movimientos WHERE persona=?", (clave,)):
        total += TIPOS_PRESTAMO[f["tipo"]][0] * f["monto"]
    return total


def _resolver_persona(con, nombre_palabras: list[str]) -> str:
    clave = " ".join(nombre_palabras)
    conocidas = personas(con)
    if clave in conocidas:
        return clave
    # "juan" cuando ya existe "juan david", o "rosa" cuando existe "tia rosa"
    # (solo si hay una única persona que coincida).
    if len(nombre_palabras) == 1:
        candidatas = [k for k in conocidas if nombre_palabras[0] in k.split()]
        if len(candidatas) == 1:
            return candidatas[0]
    return clave


def detectar_prestamo(con, monto: int | None, pal: list[str],
                      originales: dict[str, str] | None = None) -> Intencion | None:
    conjunto = set(pal)
    if not conjunto & _VERBOS_PRESTAMO:
        return None
    if conjunto & _V_RECIBIDO or {"pedi", "pedimos"} & conjunto and "prestado" in conjunto:
        subtipo, explicito = "prestamo_recibido", True
    elif conjunto & _V_DADO:
        subtipo, explicito = "prestamo_dado", True
    elif conjunto & _V_DEVOLVI:
        subtipo, explicito = "prestamo_devuelto", True
    elif conjunto & _V_DEVOLVIO:
        subtipo, explicito = "prestamo_cobrado", True
    elif conjunto & _V_PAGO_YO:
        subtipo, explicito = "prestamo_devuelto", False
    else:
        subtipo, explicito = "prestamo_cobrado", False

    # El nombre es lo que queda al quitar verbos y relleno; lo que va después de
    # "para"/"por" es una nota ("presté 20k a Juan para el bus").
    nombre, nota, en_nota = [], [], False
    for w in pal:
        if w in _CORTE_NOTA and nombre:
            en_nota = True
            continue
        if en_nota:
            nota.append(w)
        elif w not in _VERBOS_PRESTAMO and w not in _RELLENO_PRESTAMO and not w.isdigit():
            nombre.append(w)
    if not nombre:
        # "nos devolvieron 20k" sin nombre es un reembolso (ingreso), no un préstamo.
        if explicito and subtipo != "prestamo_cobrado":
            return Intencion("prestamo_sin_nombre", monto, subtipo=subtipo)
        return None

    # Si "el nombre" es una obligación (tío, tarjeta...), no es un préstamo suelto.
    claves_ob = set()
    for ob in con.execute("SELECT alias, grupo FROM obligaciones WHERE activa=1"):
        claves_ob |= {ob["alias"], ob["grupo"]}
    if set(nombre) & claves_ob:
        return None

    clave = _resolver_persona(con, nombre)
    if not explicito:
        # "Juan pagó 20k" solo es devolución si Juan les debe; si no, se deja
        # pasar como gasto/ingreso normal.
        saldo = saldo_persona(con, clave)
        if (subtipo == "prestamo_cobrado" and saldo <= 0) or \
           (subtipo == "prestamo_devuelto" and saldo >= 0):
            return None
    todo = bool(conjunto & {"todo", "toda", "completo", "completa"})
    if monto is None and not todo:
        return Intencion("prestamo_sin_monto", None, persona=clave, subtipo=subtipo)
    originales = originales or {}
    mostrar = " ".join(originales.get(w, w)[:1].upper() + originales.get(w, w)[1:].lower()
                       for w in nombre)
    return Intencion("prestamo", monto, " ".join(nota), persona=clave, subtipo=subtipo,
                     todo=todo, nombre_mostrar=mostrar)


def registrar_prestamo(con, ahora, intencion: Intencion, usuario_id, usuario):
    """Devuelve (mov_id, nombre_persona, monto, saldo_nuevo) o un mensaje de error."""
    clave, subtipo = intencion.persona, intencion.subtipo
    conocidas = personas(con)
    nombre_p = conocidas.get(clave, intencion.nombre_mostrar or clave.title())
    saldo = saldo_persona(con, clave)
    monto = intencion.monto

    if subtipo in ("prestamo_cobrado", "prestamo_devuelto"):
        debe = saldo if subtipo == "prestamo_cobrado" else -saldo
        if debe <= 0:
            if subtipo == "prestamo_cobrado":
                return (f"{nombre_p} no les debe nada 🤔. Si fue {nombre_p} quien les prestó, "
                        f"escríbanlo así: «{nombre_p} me prestó 20k».")
            return (f"Ustedes no le deben nada a {nombre_p} 🤔. Si fue un préstamo nuevo, "
                    f"escríbanlo así: «presté 20k a {nombre_p}».")
        if intencion.todo and monto is None:
            monto = debe
        if monto > debe:
            quien_debe = f"{nombre_p} les debe" if subtipo == "prestamo_cobrado" else f"Ustedes le deben a {nombre_p}"
            return (f"{quien_debe} {pesos(debe)} y escribieron {pesos(monto)}. "
                    f"Si fue más plata prestada, regístrenla aparte; si fue todo, escriban "
                    f"«{'' if subtipo == 'prestamo_cobrado' else 'le devolví '}{pesos(debe).replace('$', '')}»"
                    f" o usen la palabra «todo».")
    if not monto:
        return "¿Cuánto? Ej: «presté 50k a Juan»."

    if clave not in conocidas:
        con.execute("INSERT INTO personas(clave, nombre) VALUES(?,?)", (clave, nombre_p))
    cur = con.execute(
        """INSERT INTO movimientos (fecha, tipo, monto, categoria, descripcion,
           usuario_id, usuario, persona) VALUES (?,?,?,?,?,?,?,?)""",
        (fmt(ahora), subtipo, monto, None, intencion.descripcion, usuario_id, usuario, clave))
    con.commit()
    return cur.lastrowid, nombre_p, monto, saldo_persona(con, clave)


@dataclass
class SaldoPersona:
    clave: str
    nombre: str
    saldo: int        # + les debe a ustedes, - ustedes le deben
    desde: date       # desde cuándo hay saldo pendiente


def saldos_prestamos(con) -> list[SaldoPersona]:
    nombres = personas(con)
    res = []
    for clave, nombre_p in nombres.items():
        saldo, desde = 0, None
        for f in con.execute("SELECT fecha, tipo, monto FROM movimientos WHERE persona=? "
                             "ORDER BY fecha, id", (clave,)):
            antes = saldo
            saldo += TIPOS_PRESTAMO[f["tipo"]][0] * f["monto"]
            if antes == 0 or (antes > 0) != (saldo > 0):
                desde = date.fromisoformat(f["fecha"][:10])
        if saldo != 0:
            res.append(SaldoPersona(clave, nombre_p, saldo, desde))
    res.sort(key=lambda s: s.desde)
    return res


def hace(d: date, hoy: date) -> str:
    dias = (hoy - d).days
    if dias <= 0:
        return "hoy"
    if dias == 1:
        return "ayer"
    if dias < 14:
        return f"hace {dias} días"
    if dias < 60:
        return f"hace {dias // 7} semanas"
    return f"hace {dias // 30} meses"


def texto_prestamos(con, hoy: date) -> str:
    saldos = saldos_prestamos(con)
    nos_deben = [s for s in saldos if s.saldo > 0]
    debemos = [s for s in saldos if s.saldo < 0]
    if not saldos:
        return ("🤝 *Préstamos*\n\nNadie les debe y ustedes no le deben a nadie. 🎉\n\n"
                "Para registrar: «presté 50k a Juan» · «Juan devolvió 20k»\n"
                "«Laura me prestó 30k» · «le devolví 30k a Laura»")
    L = ["🤝 *Préstamos*"]
    if nos_deben:
        L += ["", "*Les deben:*"]
        for s in nos_deben:
            viejo = " ⏳" if (hoy - s.desde).days >= config.DIAS_PRESTAMO_VIEJO else ""
            L.append(f"• {md(s.nombre)}: {pesos(s.saldo)} ({hace(s.desde, hoy)}){viejo}")
        L.append(f"Total por cobrar: *{pesos(sum(s.saldo for s in nos_deben))}*")
    if debemos:
        L += ["", "*Ustedes deben:*"]
        for s in debemos:
            L.append(f"• {md(s.nombre)}: {pesos(-s.saldo)} ({hace(s.desde, hoy)})")
        L.append(f"Total por devolver: *{pesos(-sum(s.saldo for s in debemos))}*")
    return "\n".join(L)


def interpretar(con, texto: str) -> Intencion:
    crudo = texto.strip()
    monto, resto = extraer_monto(crudo)
    resto = resto.replace("+", "").strip()
    pal = palabras(resto)

    originales = {normalizar(w): w for w in re.findall(r"[^\W\d_]+", crudo)}
    prestamo = detectar_prestamo(con, monto, pal, originales)
    if prestamo:
        return prestamo

    if es_ingreso(crudo):
        if monto is None:
            return Intencion("nada")
        return Intencion("ingreso", monto, descripcion_ingreso(pal))

    # ¿Es pago de una obligación?
    # Primero las específicas ("atrasado") y luego los grupos ("arriendo").
    for ob in con.execute("SELECT alias, grupo FROM obligaciones WHERE activa=1 "
                          "ORDER BY (alias = grupo)"):
        claves = {ob["alias"], ob["grupo"]}
        if any(c in pal for c in claves):
            # Si nombra el alias exacto de una obligación específica (ej. "atrasado")
            # se paga solo esa; si nombra el grupo se reparte en el grupo.
            especifico = ob["alias"] in pal and ob["alias"] != ob["grupo"]
            return Intencion("pago", monto, resto,
                             grupo=None if especifico else ob["grupo"],
                             alias=ob["alias"] if especifico else None)

    if monto is None or monto < 100:   # "nos vemos a las 5" no es un gasto
        return Intencion("nada")
    return Intencion("gasto", monto, resto)


def adivinar_categoria(con, descripcion: str) -> str | None:
    pal = palabras(descripcion)
    aprendidas = {r["palabra"]: r["categoria"]
                  for r in con.execute("SELECT palabra, categoria FROM palabras "
                                       "WHERE categoria IS NOT NULL")}
    # Anya manda: "snacks anya" es de Anya, no Ocio.
    if "anya" in pal:
        return "Anya"
    for w in pal:
        if w in aprendidas:
            return aprendidas[w]
    for w in pal:
        for cat, lista in config.PALABRAS_CATEGORIA.items():
            if w in lista:
                return cat
    return None


def palabras_antojo(con) -> set[str]:
    extra = {r["palabra"] for r in con.execute("SELECT palabra FROM palabras WHERE antojo=1")}
    return set(config.PALABRAS_ANTOJO) | extra


def es_antojo(con, descripcion: str, categoria: str | None) -> bool:
    if categoria in config.CATEGORIAS_SIN_ANTOJO:
        return False
    return any(w in palabras_antojo(con) for w in palabras(descripcion))


def palabra_clave(descripcion: str) -> str | None:
    for w in palabras(descripcion):
        if w not in PALABRAS_VACIAS and not w.isdigit() and len(w) > 1:
            return w
    return None


# ---------------------------------------------------------------------------
# Registro de movimientos
# ---------------------------------------------------------------------------

def registrar_gasto(con, ahora, monto, descripcion, usuario_id, usuario, categoria=None):
    categoria = categoria or adivinar_categoria(con, descripcion)
    cat_final = categoria or "Otros"
    antojo = es_antojo(con, descripcion, cat_final)
    cur = con.execute(
        """INSERT INTO movimientos (fecha, tipo, monto, categoria, descripcion,
           usuario_id, usuario, antojo, pequeno) VALUES (?,?,?,?,?,?,?,?,?)""",
        (fmt(ahora), "gasto", monto, cat_final, descripcion, usuario_id, usuario,
         int(antojo), int(monto < config.UMBRAL_PEQUENO)),
    )
    con.commit()
    return cur.lastrowid, cat_final, antojo, categoria is None


def registrar_ingreso(con, ahora, monto, descripcion, usuario_id, usuario):
    cur = con.execute(
        """INSERT INTO movimientos (fecha, tipo, monto, categoria, descripcion,
           usuario_id, usuario) VALUES (?,?,?,?,?,?,?)""",
        (fmt(ahora), "ingreso", monto, None, descripcion, usuario_id, usuario),
    )
    con.commit()
    return cur.lastrowid


def cambiar_categoria(con, mov_id: int, categoria: str, aprender: bool = True):
    mov = con.execute("SELECT * FROM movimientos WHERE id=?", (mov_id,)).fetchone()
    if not mov or mov["tipo"] != "gasto":
        return None
    antojo = es_antojo(con, mov["descripcion"], categoria)
    con.execute("UPDATE movimientos SET categoria=?, antojo=? WHERE id=?",
                (categoria, int(antojo), mov_id))
    clave = palabra_clave(mov["descripcion"]) if aprender else None
    if clave and categoria != "Otros":
        con.execute(
            "INSERT INTO palabras(palabra, categoria) VALUES(?,?) "
            "ON CONFLICT(palabra) DO UPDATE SET categoria=excluded.categoria",
            (clave, categoria))
    con.commit()
    return clave


def aprender_palabra(con, palabra: str, categoria: str | None = None, antojo: bool | None = None):
    palabra = normalizar(palabra).strip()
    fila = con.execute("SELECT * FROM palabras WHERE palabra=?", (palabra,)).fetchone()
    cat = categoria if categoria is not None else (fila["categoria"] if fila else None)
    ant = int(antojo) if antojo is not None else (fila["antojo"] if fila else 0)
    con.execute("INSERT OR REPLACE INTO palabras(palabra, categoria, antojo) VALUES(?,?,?)",
                (palabra, cat, ant))
    con.commit()


def deshacer_ultimo(con, usuario_id: int):
    mov = con.execute(
        "SELECT * FROM movimientos WHERE usuario_id=? AND tipo!='cargo' "
        "ORDER BY id DESC LIMIT 1", (usuario_id,)).fetchone()
    if not mov:
        return None
    return eliminar_movimiento(con, mov["id"])


def eliminar_movimiento(con, mov_id: int):
    mov = con.execute("SELECT * FROM movimientos WHERE id=?", (mov_id,)).fetchone()
    if not mov:
        return None
    if mov["lote"]:
        filas = con.execute("SELECT * FROM movimientos WHERE lote=?", (mov["lote"],)).fetchall()
    else:
        filas = [mov]
    for f in filas:
        if f["tipo"] == "pago" and f["obligacion_id"]:
            con.execute("UPDATE obligaciones SET saldo = saldo + ? "
                        "WHERE id=? AND saldo IS NOT NULL", (f["monto"], f["obligacion_id"]))
        con.execute("DELETE FROM movimientos WHERE id=?", (f["id"],))
    con.commit()
    return filas


# ---------------------------------------------------------------------------
# Obligaciones (deudas y pagos recurrentes)
# ---------------------------------------------------------------------------

def _dia_mes(anio, mes, dia):
    return date(anio, mes, min(dia, calendar.monthrange(anio, mes)[1]))


def ciclo(ob, d: date) -> tuple[date, date, date]:
    """(inicio, vencimiento, fin) del ciclo que contiene la fecha d."""
    if ob["frecuencia"] == "semanal":
        inicio = d - timedelta(days=d.weekday())
        return inicio, inicio + timedelta(days=ob["dia"]), inicio + timedelta(days=6)
    inicio = d.replace(day=1)
    fin = _dia_mes(d.year, d.month, 31)
    return inicio, _dia_mes(d.year, d.month, ob["dia"]), fin


def ciclo_siguiente(ob, d: date):
    _, _, fin = ciclo(ob, d)
    return ciclo(ob, fin + timedelta(days=1))


def pagado_entre(con, ob_id, inicio: date, fin: date) -> int:
    fila = con.execute(
        "SELECT COALESCE(SUM(monto),0) s FROM movimientos WHERE tipo='pago' "
        "AND obligacion_id=? AND fecha >= ? AND fecha < ?",
        (ob_id, inicio.isoformat(), (fin + timedelta(days=1)).isoformat())).fetchone()
    return fila["s"]


def pendiente_ciclo(con, ob, d: date) -> tuple[int, date]:
    """Lo que falta por pagar en el ciclo actual y su fecha de vencimiento."""
    inicio, venc, fin = ciclo(ob, d)
    pagado = pagado_entre(con, ob["id"], inicio, fin)
    if ob["tipo"] == "recurrente":
        debido = ob["cuota"]
    else:
        debido = min(ob["cuota"], (ob["saldo"] or 0) + pagado)
    return max(0, debido - pagado), venc


@dataclass
class Proximo:
    obligacion: str
    alias: str
    monto: int
    vence: date
    dias: int
    reservar: int
    vencido: bool = False


def proximos_pagos(con, hoy: date) -> list[Proximo]:
    """Siguiente pago pendiente de cada obligación activa."""
    res = []
    for ob in con.execute("SELECT * FROM obligaciones WHERE activa=1 ORDER BY grupo, orden"):
        if ob["tipo"] == "deuda" and (ob["saldo"] or 0) <= 0:
            continue
        pend, venc = pendiente_ciclo(con, ob, hoy)
        if pend <= 0:
            _, venc, _ = ciclo_siguiente(ob, hoy)
            pend = ob["cuota"] if ob["tipo"] == "recurrente" else min(ob["cuota"], ob["saldo"])
        if pend <= 0:
            continue
        dias = (venc - hoy).days
        if dias <= 7:
            reservar = pend
        else:  # se va guardando de a poco: la parte proporcional a 7 días
            reservar = int(math.ceil(pend * 7 / dias / 1000) * 1000)
        res.append(Proximo(ob["nombre"], ob["alias"], pend, venc, dias, reservar, dias < 0))
    res.sort(key=lambda p: p.vence)
    return res


def registrar_pago(con, ahora: datetime, intencion: Intencion, usuario_id, usuario):
    """Paga una obligación o un grupo (ej. arriendo = atrasado + mes).
    Devuelve (lista de (nombre, monto, saldo_restante)), o error en texto."""
    hoy = ahora.date()
    if intencion.alias:
        obs = con.execute("SELECT * FROM obligaciones WHERE alias=? AND activa=1",
                          (intencion.alias,)).fetchall()
    else:
        obs = con.execute("SELECT * FROM obligaciones WHERE grupo=? AND activa=1 "
                          "ORDER BY orden", (intencion.grupo,)).fetchall()
    obs = [o for o in obs if not (o["tipo"] == "deuda" and (o["saldo"] or 0) <= 0)]
    if not obs:
        return "Esa obligación ya está saldada 🎉"

    pendientes = {o["id"]: pendiente_ciclo(con, o, hoy)[0] for o in obs}
    monto = intencion.monto
    if monto is None:
        monto = sum(pendientes.values())
        if monto == 0:
            return ("Ya está al día este periodo. Si quieren abonar más, "
                    "escriban el monto, ej: «tarjeta 50000».")

    reparto: dict[int, int] = {}
    restante = monto
    # 1) cubrir lo pendiente del periodo, en orden (atrasado primero)
    for o in obs:
        tomar = min(restante, pendientes[o["id"]])
        if tomar:
            reparto[o["id"]] = tomar
            restante -= tomar
    # 2) excedente: abono extra a deudas (hasta su saldo)
    for o in obs:
        if restante and o["tipo"] == "deuda":
            cupo = o["saldo"] - reparto.get(o["id"], 0)
            tomar = min(restante, max(cupo, 0))
            if tomar:
                reparto[o["id"]] = reparto.get(o["id"], 0) + tomar
                restante -= tomar
    # 3) lo que sobre va a la última (ej. adelanto de arriendo)
    if restante:
        ultimo = obs[-1]["id"]
        reparto[ultimo] = reparto.get(ultimo, 0) + restante

    lote = uuid.uuid4().hex[:10]
    resultado = []
    for o in obs:
        m = reparto.get(o["id"])
        if not m:
            continue
        con.execute(
            """INSERT INTO movimientos (fecha, tipo, monto, categoria, descripcion,
               usuario_id, usuario, obligacion_id, lote) VALUES (?,?,?,?,?,?,?,?,?)""",
            (fmt(ahora), "pago", m, o["categoria"], o["nombre"], usuario_id, usuario,
             o["id"], lote))
        saldo = None
        if o["tipo"] == "deuda":
            saldo = max(0, o["saldo"] - m)
            con.execute("UPDATE obligaciones SET saldo=? WHERE id=?", (saldo, o["id"]))
        resultado.append((o["nombre"], m, saldo))
    con.commit()
    return resultado


def trasladar_atrasos(con, hoy: date) -> list[str]:
    """Si un pago recurrente (arriendo) no se completó en su periodo, lo que
    faltó pasa a la deuda «atrasada» de su grupo. Se corre cada día; no repite."""
    avisos = []
    creada = date.fromisoformat(db.obtener_ajuste(con, "creada", hoy.isoformat()))
    for ob in con.execute("SELECT * FROM obligaciones WHERE activa=1 AND tipo='recurrente'").fetchall():
        inicio_actual, _, _ = ciclo(ob, hoy)
        ini_prev, _, fin_prev = ciclo(ob, inicio_actual - timedelta(days=1))
        if fin_prev < creada:
            continue  # periodo anterior a que existiera el bot
        clave = f"atraso_{ob['id']}_{ini_prev.isoformat()}"
        if db.obtener_ajuste(con, clave):
            continue
        falta = ob["cuota"] - pagado_entre(con, ob["id"], ini_prev, fin_prev)
        db.guardar_ajuste(con, clave, max(falta, 0))
        if falta <= 0:
            continue
        deuda = con.execute("SELECT * FROM obligaciones WHERE grupo=? AND tipo='deuda' "
                            "ORDER BY orden LIMIT 1", (ob["grupo"],)).fetchone()
        if deuda:
            nuevo = (deuda["saldo"] or 0) + falta
            con.execute("UPDATE obligaciones SET saldo=?, cuota=?, activa=1, "
                        "saldo_inicial=COALESCE(saldo_inicial,0)+? WHERE id=?",
                        (nuevo, nuevo, falta, deuda["id"]))
            deuda_id = deuda["id"]
        else:
            cur = con.execute(
                """INSERT INTO obligaciones (nombre, alias, grupo, tipo, categoria, saldo,
                   saldo_inicial, cuota, frecuencia, dia, orden, creada)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"{ob['nombre']} atrasado", f"{ob['alias']}atrasado", ob["grupo"], "deuda",
                 ob["categoria"], falta, falta, falta, ob["frecuencia"], ob["dia"], -1,
                 hoy.isoformat()))
            deuda_id = cur.lastrowid
        con.execute(
            """INSERT INTO movimientos (fecha, tipo, monto, categoria, descripcion,
               obligacion_id) VALUES (?,?,?,?,?,?)""",
            (fmt(datetime.combine(hoy, datetime.min.time())), "cargo", falta,
             ob["categoria"], f"Faltante de {ob['nombre']}", deuda_id))
        con.commit()
        avisos.append(f"⚠️ Del {ob['nombre'].lower()} del periodo anterior faltaron "
                      f"{pesos(falta)}; quedó sumado como atrasado.")
    return avisos


def deuda_total(con) -> int:
    return con.execute("SELECT COALESCE(SUM(saldo),0) s FROM obligaciones "
                       "WHERE tipo='deuda' AND activa=1").fetchone()["s"]


def deuda_total_en(con, momento: datetime) -> int:
    """Deuda total como estaba en un momento pasado (reconstruida)."""
    actual = deuda_total(con)
    pagos = con.execute("SELECT COALESCE(SUM(m.monto),0) s FROM movimientos m "
                        "JOIN obligaciones o ON o.id=m.obligacion_id "
                        "WHERE m.tipo='pago' AND o.tipo='deuda' AND m.fecha>=?",
                        (fmt(momento),)).fetchone()["s"]
    cargos = con.execute("SELECT COALESCE(SUM(monto),0) s FROM movimientos "
                         "WHERE tipo='cargo' AND fecha>=?", (fmt(momento),)).fetchone()["s"]
    return actual + pagos - cargos


# ---------------------------------------------------------------------------
# Plata libre
# ---------------------------------------------------------------------------

def disponible(con) -> int:
    base = int(db.obtener_ajuste(con, "saldo_base", 0))
    base_id = int(db.obtener_ajuste(con, "saldo_base_id", 0))
    fila = con.execute(
        "SELECT COALESCE(SUM(CASE WHEN tipo IN ('ingreso','prestamo_cobrado','prestamo_recibido') "
        "THEN monto WHEN tipo IN ('gasto','pago','prestamo_dado','prestamo_devuelto') "
        "THEN -monto ELSE 0 END),0) s "
        "FROM movimientos WHERE id > ?", (base_id,)).fetchone()
    return base + fila["s"]


def fijar_saldo(con, monto: int):
    ultimo = con.execute("SELECT COALESCE(MAX(id),0) m FROM movimientos").fetchone()["m"]
    db.guardar_ajuste(con, "saldo_base", monto)
    db.guardar_ajuste(con, "saldo_base_id", ultimo)


@dataclass
class EstadoLibre:
    disponible: int
    reservar: int
    libre: int
    proximos: list = field(default_factory=list)
    saldo_configurado: bool = False
    por_cobrar: int = 0
    por_devolver: int = 0


def estado_libre(con, hoy: date) -> EstadoLibre:
    prox = proximos_pagos(con, hoy)
    disp = disponible(con)
    reservar = sum(p.reservar for p in prox)
    saldos = saldos_prestamos(con)
    return EstadoLibre(disp, reservar, disp - reservar, prox,
                       db.obtener_ajuste(con, "saldo_base") is not None,
                       sum(s.saldo for s in saldos if s.saldo > 0),
                       -sum(s.saldo for s in saldos if s.saldo < 0))


def texto_libre(est: EstadoLibre, detalle=True) -> str:
    lineas = []
    if detalle and est.proximos:
        lineas.append("*Lo que viene:*")
        for p in est.proximos:
            if p.vencido:
                cuando = f"⚠️ vencido desde {fecha_corta(p.vence)}"
            elif p.dias == 0:
                cuando = "vence *hoy*"
            else:
                cuando = f"{fecha_corta(p.vence)} (en {p.dias} d)"
            extra = "" if p.reservar == p.monto else f" → guardar {pesos(p.reservar)} esta semana"
            lineas.append(f"• {p.obligacion}: {pesos(p.monto)} · {cuando}{extra}")
        lineas.append("")
    lineas.append(f"Disponible: {pesos(est.disponible)}")
    lineas.append(f"Apartar: {pesos(est.reservar)}")
    if est.libre >= 0:
        lineas.append(f"🟢 *Libre para gastar: {pesos(est.libre)}*")
    else:
        lineas.append(f"🔴 *Faltan {pesos(-est.libre)}* para cubrir lo que viene")
    if detalle and (est.por_cobrar or est.por_devolver):
        partes = []
        if est.por_cobrar:
            partes.append(f"les deben {pesos(est.por_cobrar)}")
        if est.por_devolver:
            partes.append(f"ustedes deben {pesos(est.por_devolver)}")
        lineas.append(f"🤝 Préstamos: {' · '.join(partes)} (/prestamos)")
    if not est.saldo_configurado:
        lineas.append("\n_Tip: usen /saldo con la plata que tienen hoy entre todas "
                      "las cuentas para que el disponible sea exacto._")
    return "\n".join(lineas)


# ---------------------------------------------------------------------------
# Resúmenes
# ---------------------------------------------------------------------------

@dataclass
class Resumen:
    desde: datetime
    hasta: datetime
    ingresos: int = 0
    gastos: int = 0
    pagos: int = 0
    por_categoria: dict = field(default_factory=dict)
    pequenos_n: int = 0
    pequenos_total: int = 0
    antojos_n: int = 0
    antojos_total: int = 0
    antojos_top: list = field(default_factory=list)
    por_persona: dict = field(default_factory=dict)
    otros: list = field(default_factory=list)
    deuda_inicio: int = 0
    deuda_fin: int = 0
    # préstamos con personas (no cuentan como gasto ni ingreso)
    prestado: int = 0          # lo que ustedes prestaron
    cobrado: int = 0           # lo que les devolvieron
    pedido: int = 0            # lo que les prestaron
    devuelto: int = 0          # lo que ustedes devolvieron
    por_cobrar: int = 0
    por_devolver: int = 0
    viejos: list = field(default_factory=list)   # SaldoPersona con más de DIAS_PRESTAMO_VIEJO


def resumen(con, desde: datetime, hasta: datetime) -> Resumen:
    r = Resumen(desde, hasta)
    filas = con.execute("SELECT * FROM movimientos WHERE fecha>=? AND fecha<? ORDER BY fecha",
                        (fmt(desde), fmt(hasta))).fetchall()
    antojo_words = palabras_antojo(con)
    conteo_antojos: dict[str, list] = {}
    campos_prestamo = {"prestamo_dado": "prestado", "prestamo_cobrado": "cobrado",
                       "prestamo_recibido": "pedido", "prestamo_devuelto": "devuelto"}
    for f in filas:
        if f["tipo"] in campos_prestamo:
            campo = campos_prestamo[f["tipo"]]
            setattr(r, campo, getattr(r, campo) + f["monto"])
            continue
        if f["tipo"] == "ingreso":
            r.ingresos += f["monto"]
            continue
        if f["tipo"] not in ("gasto", "pago"):
            continue
        if f["tipo"] == "gasto":
            r.gastos += f["monto"]
        else:
            r.pagos += f["monto"]
        r.por_categoria[f["categoria"]] = r.por_categoria.get(f["categoria"], 0) + f["monto"]
        quien = f["usuario"] or "?"
        r.por_persona[quien] = r.por_persona.get(quien, 0) + f["monto"]
        if f["tipo"] == "gasto":
            if f["pequeno"]:
                r.pequenos_n += 1
                r.pequenos_total += f["monto"]
            if f["antojo"]:
                r.antojos_n += 1
                r.antojos_total += f["monto"]
                clave = next((w for w in palabras(f["descripcion"]) if w in antojo_words),
                             "antojo")
                c = conteo_antojos.setdefault(clave, [0, 0])
                c[0] += 1
                c[1] += f["monto"]
            if f["categoria"] == "Otros":
                r.otros.append((f["descripcion"] or "(sin descripción)", f["monto"]))
    r.antojos_top = sorted(conteo_antojos.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:3]
    hoy_r = (hasta - timedelta(seconds=1)).date()
    for s_p in saldos_prestamos(con):
        if s_p.saldo > 0:
            r.por_cobrar += s_p.saldo
        else:
            r.por_devolver -= s_p.saldo
        if (hoy_r - s_p.desde).days >= config.DIAS_PRESTAMO_VIEJO:
            r.viejos.append(s_p)
    r.deuda_inicio = deuda_total_en(con, desde)
    r.deuda_fin = deuda_total_en(con, hasta)
    return r


def _comparar(actual: int, antes: int) -> str:
    if antes == 0:
        return ""
    dif = actual - antes
    if dif == 0:
        return " (igual que antes)"
    flecha = "🔺" if dif > 0 else "🔻"
    return f" ({flecha} {pesos(abs(dif))} vs. periodo anterior)"


def texto_resumen(r: Resumen, anterior: Resumen | None, titulo: str) -> str:
    L = [f"📊 *{titulo}*", f"_{fecha_corta(r.desde.date())} – {fecha_corta((r.hasta - timedelta(seconds=1)).date())}_", ""]
    L.append(f"💰 Entró: *{pesos(r.ingresos)}*")
    L.append(f"💸 Salió: *{pesos(r.gastos + r.pagos)}*  "
             f"(gastos {pesos(r.gastos)} · obligaciones {pesos(r.pagos)})")
    balance = r.ingresos - r.gastos - r.pagos
    L.append(f"{'🟢' if balance >= 0 else '🔴'} Balance: *{pesos(balance)}*")

    if r.por_categoria:
        L += ["", "*Por categoría:*"]
        for cat, m in sorted(r.por_categoria.items(), key=lambda kv: -kv[1]):
            L.append(f"{config.EMOJI.get(cat, '•')} {cat}: {pesos(m)}")

    L += ["", "*Gastos hormiga*"]
    L.append(f"🍬 Antojos: {r.antojos_n} compras, {pesos(r.antojos_total)}"
             + (_comparar(r.antojos_total, anterior.antojos_total) if anterior else ""))
    if r.antojos_top:
        top = ", ".join(f"{w} ({n}× · {pesos(t)})" for w, (n, t) in r.antojos_top)
        L.append(f"   Lo más repetido: {top}")
    L.append(f"🪙 Pequeños (< {pesos(config.UMBRAL_PEQUENO)}): {r.pequenos_n} compras, "
             f"{pesos(r.pequenos_total)}"
             + (_comparar(r.pequenos_total, anterior.pequenos_total) if anterior else ""))

    L += ["", "*Deudas*"]
    bajo = r.deuda_inicio - r.deuda_fin
    if bajo > 0:
        L.append(f"📉 Bajaron {pesos(bajo)}: de {pesos(r.deuda_inicio)} a *{pesos(r.deuda_fin)}*")
    elif bajo < 0:
        L.append(f"📈 Subieron {pesos(-bajo)}: ahora *{pesos(r.deuda_fin)}*")
    else:
        L.append(f"Sin cambios: *{pesos(r.deuda_fin)}*")

    hay_mov = r.prestado or r.cobrado or r.pedido or r.devuelto
    if hay_mov or r.por_cobrar or r.por_devolver:
        L += ["", "*🤝 Préstamos*"]
        partes = [(r.prestado, "Prestaron"), (r.cobrado, "les devolvieron"),
                  (r.pedido, "les prestaron"), (r.devuelto, "ustedes devolvieron")]
        texto_mov = " · ".join(f"{t} {pesos(m)}" for m, t in partes if m)
        if texto_mov:
            L.append(texto_mov[0].upper() + texto_mov[1:])
        if r.por_cobrar:
            L.append(f"Les deben en total: *{pesos(r.por_cobrar)}*")
        if r.por_devolver:
            L.append(f"Ustedes deben en total: *{pesos(r.por_devolver)}*")
        hoy_r = (r.hasta - timedelta(seconds=1)).date()
        for s_p in r.viejos:
            if s_p.saldo > 0:
                L.append(f"⏳ Recuerden cobrarle a {md(s_p.nombre)}: {pesos(s_p.saldo)} "
                         f"({hace(s_p.desde, hoy_r)})")
            else:
                L.append(f"⏳ Pendiente devolverle a {md(s_p.nombre)}: {pesos(-s_p.saldo)} "
                         f"({hace(s_p.desde, hoy_r)})")

    if len(r.por_persona) > 1:
        L += ["", "*Quién registró salidas:* " +
              " · ".join(f"{md(p)} {pesos(m)}" for p, m in r.por_persona.items())]

    if r.otros:
        L += ["", "*📦 En «Otros»:*"]
        for desc, m in r.otros[:10]:
            L.append(f"• {md(desc)}: {pesos(m)}")
        repetidas = sugerir_categorias(r.otros)
        if repetidas:
            L.append(f"💡 Se repite «{repetidas[0]}». ¿Crear una categoría? "
                     f"Si quieren, me dicen y la agrego.")
    return "\n".join(L)


def sugerir_categorias(otros) -> list[str]:
    conteo: dict[str, int] = {}
    for desc, _ in otros:
        for w in set(palabras(desc)):
            if w not in PALABRAS_VACIAS and len(w) > 2:
                conteo[w] = conteo.get(w, 0) + 1
    return [w for w, n in sorted(conteo.items(), key=lambda kv: -kv[1]) if n >= 2]


def semana_de(d: date) -> tuple[datetime, datetime]:
    inicio = datetime.combine(d - timedelta(days=d.weekday()), datetime.min.time())
    return inicio, inicio + timedelta(days=7)


def mes_de(d: date) -> tuple[datetime, datetime]:
    inicio = datetime(d.year, d.month, 1)
    fin = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return inicio, fin


def texto_deudas(con, hoy: date) -> str:
    L = ["💳 *Obligaciones*", ""]
    total = 0
    for ob in con.execute("SELECT * FROM obligaciones WHERE activa=1 ORDER BY grupo, orden"):
        pend, venc = pendiente_ciclo(con, ob, hoy)
        cada = (f"cada {DIAS_SEMANA[ob['dia']]}" if ob["frecuencia"] == "semanal"
                else f"el {ob['dia']} de cada mes")
        if ob["tipo"] == "deuda":
            if (ob["saldo"] or 0) <= 0:
                L.append(f"✅ *{ob['nombre']}* — ¡pagada!")
                continue
            total += ob["saldo"]
            ini = ob["saldo_inicial"] or ob["saldo"]
            prog = 1 - ob["saldo"] / ini if ini else 0
            barra = "▓" * round(prog * 10) + "░" * (10 - round(prog * 10))
            restan = math.ceil(ob["saldo"] / ob["cuota"]) if ob["cuota"] else 0
            unidad = ("semana" if ob["frecuencia"] == "semanal" else "mes") if restan == 1 \
                else ("semanas" if ob["frecuencia"] == "semanal" else "meses")
            L.append(f"*{ob['nombre']}* (`{ob['alias']}`)")
            L.append(f"   Debemos {pesos(ob['saldo'])} de {pesos(ini)}")
            L.append(f"   {barra} {prog:.0%} · cuota {pesos(ob['cuota'])} {cada} · ~{restan} {unidad}")
        else:
            L.append(f"*{ob['nombre']}* (`{ob['alias']}`) — {pesos(ob['cuota'])} {cada}")
        estado = (f"   Este periodo: faltan {pesos(pend)} ({fecha_corta(venc)})"
                  if pend else "   Este periodo: ✅ al día")
        L.append(estado)
    a_personas = [s_p for s_p in saldos_prestamos(con) if s_p.saldo < 0]
    if a_personas:
        L += ["", "*A personas* (sin fecha fija)"]
        for s_p in a_personas:
            L.append(f"*{md(s_p.nombre)}*: {pesos(-s_p.saldo)} ({hace(s_p.desde, hoy)})")
    L += ["", f"*Deuda total: {pesos(total)}*"]
    if a_personas:
        L.append(f"_+ {pesos(-sum(s.saldo for s in a_personas))} a personas_")
    return "\n".join(L)


def texto_movimientos(filas, nombres: dict | None = None) -> str:
    nombres = nombres or {}
    if not filas:
        return "No hay movimientos todavía."
    L = []
    for f in filas:
        if f["tipo"] in TIPOS_PRESTAMO:
            signo = "+" if TIPOS_PRESTAMO[f["tipo"]][1] > 0 else "−"
            etiqueta = f"🤝 {ETIQUETA_PRESTAMO[f['tipo']]} {md(nombres.get(f['persona'], f['persona']))}"
        else:
            signo = "+" if f["tipo"] == "ingreso" else "−"
            etiqueta = f["categoria"] or "Ingreso"
        extra = " 🍬" if f["antojo"] else ""
        desc = f" · {md(f['descripcion'])}" if f["descripcion"] else ""
        L.append(f"`{f['fecha'][5:16]}` {signo}{pesos(f['monto'])} · {etiqueta}"
                 f"{desc}{extra} _({md(f['usuario'] or 'bot')})_")
    return "\n".join(L)
