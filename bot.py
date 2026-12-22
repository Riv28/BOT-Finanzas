"""Bot de Telegram de finanzas en pareja.

Arrancar:  python bot.py
"""
import functools
import logging
import os
import tempfile
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

import config
import db
import graficas
import nucleo
from nucleo import md, pesos

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("finanzas")

CON = None  # conexión a la base de datos, se abre en main()

AYUDA = f"""👋 *Así se usa el bot*

*Gastos* — solo escriban monto y qué fue:
`8000 gomitas`  ·  `25k mercado d1`  ·  `12 mil uber`
Si no reconozco la palabra, les pregunto la categoría y la aprendo.

*Ingresos* — con `+` adelante o como lo dirían normal:
`+100000 pago diseño`  ·  `me pagaron 100k`  ·  `recibí 1.2M`
También: `/ingreso 100000 diseño` (se suma solo, no hay que tocar el saldo)

*Pagos de deudas y arriendo* — nombren la obligación:
`tio 50000`  ·  `tarjeta 150k`  ·  `colchon 250000`
`arriendo 1560000` (cubre primero lo atrasado y luego el mes)
`pago tio` (sin monto = paga la cuota pendiente)

*Préstamos con personas* (no cuentan como gasto ni ingreso)
`presté 50k a Juan`  ·  `Juan devolvió 20k`  ·  `Juan pagó todo`
`Laura me prestó 30k`  ·  `le devolví 30k a Laura`

*Consultas*
/libre — cuánto pueden gastar y qué deben apartar
/prestamos — quién les debe y a quién le deben
/deudas — saldos y progreso
/semana · /mes — resumen hasta hoy
/ultimos — últimos movimientos
/deshacer — borra el último movimiento que registraste

*Ajustes*
/saldo 350000 — fijar la plata que tienen hoy entre todas las cuentas
/saldo +20000 o /saldo -5000 — corregir un descuadre
/editar tarjeta dia 15 — cambia saldo, cuota, dia o nombre
/nueva\\_deuda celular 600000 100000 mensual 10
/aprender peluqueria Otros — enseñar una palabra
/antojo pandebono — marcar una palabra como antojo
/categorias · /respaldo · /id

Gastos menores a {pesos(config.UMBRAL_PEQUENO)} cuentan como *pequeños*; gomitas, café, energizantes y similares como *antojos* 🍬.
Cierre semanal: domingos 6 p.m."""


# ---------------------------------------------------------------------------
# Utilidades de Telegram
# ---------------------------------------------------------------------------

def permitido(func):
    @functools.wraps(func)
    async def envoltura(update: Update, context: ContextTypes.DEFAULT_TYPE):
        u = update.effective_user
        if not u or u.id not in config.USUARIOS_PERMITIDOS:
            if update.effective_chat and update.effective_chat.type == "private" and update.message:
                await update.message.reply_text(
                    "No estás autorizado para usar este bot. Usa /id para ver tu número "
                    "y agrégalo a USUARIOS_PERMITIDOS en el archivo .env.")
            if update.callback_query:
                await update.callback_query.answer("No autorizado")
            return
        return await func(update, context)
    return envoltura


async def responder(update: Update, texto: str, **kw):
    try:
        return await update.effective_message.reply_text(texto, parse_mode=ParseMode.MARKDOWN, **kw)
    except BadRequest:
        return await update.effective_message.reply_text(texto.replace("*", "").replace("_", ""), **kw)


async def enviar(context, chat_id: int, texto: str, **kw):
    if not chat_id:
        log.warning("CHAT_GRUPO no configurado; no se envía: %s", texto[:60])
        return
    try:
        await context.bot.send_message(chat_id, texto, parse_mode=ParseMode.MARKDOWN, **kw)
    except BadRequest:
        await context.bot.send_message(chat_id, texto.replace("*", "").replace("_", ""), **kw)


def nombre(update: Update) -> str:
    return update.effective_user.first_name or update.effective_user.username or "?"


def teclado_categorias(mov_id: int) -> InlineKeyboardMarkup:
    botones = [InlineKeyboardButton(f"{config.EMOJI[c]} {c}", callback_data=f"cat:{mov_id}:{i}")
               for i, c in enumerate(config.CATEGORIAS) if c not in ("Arriendo", "Deudas")]
    filas = [botones[i:i + 3] for i in range(0, len(botones), 3)]
    return InlineKeyboardMarkup(filas)


def teclado_gasto(mov_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✏️ Categoría", callback_data=f"cambiar:{mov_id}"),
        InlineKeyboardButton("↩️ Deshacer", callback_data=f"borrar:{mov_id}"),
    ]])


def linea_libre() -> str:
    est = nucleo.estado_libre(CON, nucleo.ahora_local().date())
    if est.libre >= 0:
        return f"🟢 Libre: {pesos(est.libre)}"
    return f"🔴 Faltan {pesos(-est.libre)} para lo que viene"


# ---------------------------------------------------------------------------
# Mensajes de texto: gastos, ingresos y pagos
# ---------------------------------------------------------------------------

@permitido
async def mensaje(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.effective_message.text or ""
    ahora = nucleo.ahora_local()
    uid, quien = update.effective_user.id, nombre(update)
    intento = nucleo.interpretar(CON, texto)

    if intento.tipo == "nada":
        if update.effective_chat.type == "private":
            await responder(update, "No encontré un monto 🤔. Ej: `8000 gomitas`, "
                                    "`+300000 trabajo` o `tio 50000`. /ayuda")
        return

    if intento.tipo == "ingreso":
        await responder_ingreso(update, ahora, intento.monto, intento.descripcion)
        return

    if intento.tipo == "prestamo_sin_nombre":
        await responder(update, "¿A quién? 🤔 Escriban el nombre, ej: `presté 50k a Juan` "
                                "o `Laura me prestó 30k`.")
        return
    if intento.tipo == "prestamo_sin_monto":
        await responder(update, "¿Cuánto? 🤔 Ej: `presté 50k a Juan`. Para saldar todo: "
                                "`Juan pagó todo`.")
        return
    if intento.tipo == "prestamo":
        res = nucleo.registrar_prestamo(CON, ahora, intento, uid, quien)
        if isinstance(res, str):
            await responder(update, res)
            return
        mov_id, persona, monto, saldo = res
        titulo = {
            "prestamo_dado": f"🤝 *Le prestaron {pesos(monto)} a {md(persona)}*",
            "prestamo_cobrado": f"🤝 *{md(persona)} devolvió {pesos(monto)}*",
            "prestamo_recibido": f"🤝 *{md(persona)} les prestó {pesos(monto)}*",
            "prestamo_devuelto": f"🤝 *Le devolvieron {pesos(monto)} a {md(persona)}*",
        }[intento.subtipo]
        if saldo > 0:
            estado = f"{md(persona)} les debe *{pesos(saldo)}*"
        elif saldo < 0:
            estado = f"Ustedes le deben a {md(persona)} *{pesos(-saldo)}*"
        else:
            estado = f"✅ ¡Quedaron a paz y salvo con {md(persona)}!"
        await responder(update, f"{titulo}\n{estado}\n{linea_libre()}",
                        reply_markup=InlineKeyboardMarkup([[
                            InlineKeyboardButton("↩️ Deshacer", callback_data=f"borrar:{mov_id}")]]))
        return

    if intento.tipo == "pago":
        res = nucleo.registrar_pago(CON, ahora, intento, uid, quien)
        if isinstance(res, str):
            await responder(update, res)
            return
        L = ["✅ *Pago registrado*"]
        for nom, m, saldo in res:
            L.append(f"• {nom}: {pesos(m)}" + (f" → quedan {pesos(saldo)}" if saldo is not None else ""))
            if saldo == 0:
                L.append(f"🎉🎉 ¡{nom} quedó PAGADA! 🎉🎉")
        L.append("")
        L.append(linea_libre())
        await responder(update, "\n".join(L))
        return

    mov_id, cat, antojo, sin_categoria = nucleo.registrar_gasto(
        CON, ahora, intento.monto, intento.descripcion, uid, quien)
    if sin_categoria:
        await responder(update, f"Anotado {pesos(intento.monto)} «{md(intento.descripcion)}». "
                                "¿Qué categoría es? (si no eligen, queda en Otros)",
                        reply_markup=teclado_categorias(mov_id))
        return
    etiquetas = [f"{config.EMOJI[cat]} {cat}"]
    if antojo:
        etiquetas.append("🍬 antojo")
    elif intento.monto < config.UMBRAL_PEQUENO:
        etiquetas.append("🪙 pequeño")
    await responder(update, f"✅ {pesos(intento.monto)} · " + " · ".join(etiquetas) + "\n" + linea_libre(),
                    reply_markup=teclado_gasto(mov_id))


async def responder_ingreso(update: Update, ahora, monto: int, descripcion: str):
    mov_id = nucleo.registrar_ingreso(CON, ahora, monto, descripcion,
                                      update.effective_user.id, nombre(update))
    est = nucleo.estado_libre(CON, ahora.date())
    detalle = f" · {md(descripcion)}" if descripcion else ""
    await responder(update, f"💰 *Entraron {pesos(monto)}*{detalle} ({md(nombre(update))})\n\n"
                            + nucleo.texto_libre(est),
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("↩️ Deshacer", callback_data=f"borrar:{mov_id}")]]))


async def botones(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id not in config.USUARIOS_PERMITIDOS:
        await q.answer("No autorizado")
        return
    accion, *resto = q.data.split(":")
    if accion == "cambiar":
        await q.answer()
        await q.edit_message_reply_markup(teclado_categorias(int(resto[0])))
    elif accion == "cat":
        mov_id, idx = int(resto[0]), int(resto[1])
        cat = config.CATEGORIAS[idx]
        clave = nucleo.cambiar_categoria(CON, mov_id, cat)
        mov = CON.execute("SELECT * FROM movimientos WHERE id=?", (mov_id,)).fetchone()
        if not mov:
            await q.answer("Ese movimiento ya no existe")
            return
        await q.answer(f"Guardado en {cat}")
        txt = f"✅ {pesos(mov['monto'])} · {config.EMOJI[cat]} {cat}"
        if mov["antojo"]:
            txt += " · 🍬 antojo"
        if clave and cat != "Otros":
            txt += f"\n_Aprendí: «{md(clave)}» → {cat}_"
        try:
            await q.edit_message_text(txt, parse_mode=ParseMode.MARKDOWN,
                                      reply_markup=teclado_gasto(mov_id))
        except BadRequest:
            pass
    elif accion == "borrar":
        filas = nucleo.eliminar_movimiento(CON, int(resto[0]))
        await q.answer("Borrado" if filas else "Ya estaba borrado")
        try:
            await q.edit_message_text("↩️ Movimiento borrado")
        except BadRequest:
            pass


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------

async def cmd_id(update: Update, context):
    await update.effective_message.reply_text(
        f"Tu ID de usuario: {update.effective_user.id}\n"
        f"ID de este chat: {update.effective_chat.id}")


@permitido
async def cmd_ayuda(update, context):
    await responder(update, AYUDA)


@permitido
async def cmd_libre(update, context):
    est = nucleo.estado_libre(CON, nucleo.ahora_local().date())
    await responder(update, nucleo.texto_libre(est))


@permitido
async def cmd_deudas(update, context):
    await responder(update, nucleo.texto_deudas(CON, nucleo.ahora_local().date()))


@permitido
async def cmd_semana(update, context):
    ahora = nucleo.ahora_local() + timedelta(minutes=1)  # incluye lo recién anotado
    ini, _ = nucleo.semana_de(ahora.date())
    r = nucleo.resumen(CON, ini, ahora)
    ant = nucleo.resumen(CON, ini - timedelta(days=7), ahora - timedelta(days=7))
    await responder(update, nucleo.texto_resumen(r, ant, "Semana hasta ahora"))


@permitido
async def cmd_mes(update, context):
    ahora = nucleo.ahora_local() + timedelta(minutes=1)
    ini, _ = nucleo.mes_de(ahora.date())
    r = nucleo.resumen(CON, ini, ahora)
    await update.effective_message.reply_photo(graficas.grafica_periodo(CON, r))
    await responder(update, nucleo.texto_resumen(r, None, "Mes hasta ahora"))


@permitido
async def cmd_prestamos(update, context):
    await responder(update, nucleo.texto_prestamos(CON, nucleo.ahora_local().date()))


@permitido
async def cmd_ultimos(update, context):
    filas = CON.execute("SELECT * FROM movimientos WHERE tipo!='cargo' "
                        "ORDER BY id DESC LIMIT 12").fetchall()
    await responder(update, "🧾 *Últimos movimientos*\n" + nucleo.texto_movimientos(filas, nucleo.personas(CON)))


@permitido
async def cmd_deshacer(update, context):
    filas = nucleo.deshacer_ultimo(CON, update.effective_user.id)
    if not filas:
        await responder(update, "No tienes movimientos para deshacer.")
        return
    total = sum(f["monto"] for f in filas)
    await responder(update, f"↩️ Borrado: {pesos(total)} · {md(filas[0]['descripcion'] or filas[0]['categoria'] or nucleo.personas(CON).get(filas[0]['persona'] or '', '') or 'ingreso')}")


@permitido
async def cmd_ingreso(update, context):
    texto = " ".join(context.args)
    monto, resto = nucleo.extraer_monto(texto)
    if monto is None:
        await responder(update, "Escribe el monto y, si quieres, de dónde vino:\n"
                                "`/ingreso 100000 pago diseño`")
        return
    await responder_ingreso(update, nucleo.ahora_local(), monto,
                            nucleo.descripcion_ingreso(nucleo.palabras(resto)))


@permitido
async def cmd_saldo(update, context):
    if not context.args:
        await responder(update, f"Disponible según el bot: *{pesos(nucleo.disponible(CON))}*\n"
                                "Para corregirlo: `/saldo 350000` con la plata que tienen hoy "
                                "sumando todas las cuentas y el efectivo.")
        return
    texto = " ".join(context.args).strip()
    monto, _ = nucleo.extraer_monto(texto)
    if monto is None:
        await responder(update, "Escribe el monto, ej: `/saldo 350000`")
        return
    if texto.startswith(("+", "-")):
        # /saldo +100000 o /saldo -5000: corrige sumando o restando, sin contarlo como
        # ingreso ni gasto (para descuadres, no para plata que entró o salió).
        actual = nucleo.disponible(CON)
        nuevo = actual + monto if texto.startswith("+") else actual - monto
        nucleo.fijar_saldo(CON, nuevo)
        msg = (f"Listo, disponible ajustado de {pesos(actual)} a {pesos(nuevo)}.\n"
               "_Si esa plata fue un pago que recibieron, mejor regístrenla como ingreso "
               "(`+100000 ...`) para que salga en los cierres._")
    else:
        nucleo.fijar_saldo(CON, monto)
        msg = f"Listo, disponible fijado en {pesos(monto)}."
    est = nucleo.estado_libre(CON, nucleo.ahora_local().date())
    await responder(update, msg + "\n\n" + nucleo.texto_libre(est))


@permitido
async def cmd_editar(update, context):
    campos = {"saldo", "cuota", "dia", "nombre"}
    if len(context.args) < 3 or context.args[1].lower() not in campos:
        await responder(update, "Uso: `/editar <alias> <saldo|cuota|dia|nombre> <valor>`\n"
                                "Ej: `/editar tarjeta dia 15` · `/editar tio saldo 800000`\n"
                                "Los alias están en /deudas.")
        return
    alias, campo = nucleo.normalizar(context.args[0]), context.args[1].lower()
    valor_txt = " ".join(context.args[2:])
    ob = CON.execute("SELECT * FROM obligaciones WHERE alias=?", (alias,)).fetchone()
    if not ob:
        await responder(update, f"No conozco «{md(alias)}». Mira los alias en /deudas.")
        return
    if campo == "nombre":
        CON.execute("UPDATE obligaciones SET nombre=? WHERE id=?", (valor_txt, ob["id"]))
    elif campo == "dia":
        dia = valor_txt.lower()
        if ob["frecuencia"] == "semanal":
            dias = [nucleo.normalizar(d) for d in nucleo.DIAS_SEMANA]
            if nucleo.normalizar(dia) not in dias:
                await responder(update, "Para pagos semanales escribe el día: lunes, martes…")
                return
            valor = dias.index(nucleo.normalizar(dia))
        else:
            if not dia.isdigit() or not 1 <= int(dia) <= 31:
                await responder(update, "El día debe ser un número del 1 al 31.")
                return
            valor = int(dia)
        CON.execute("UPDATE obligaciones SET dia=? WHERE id=?", (valor, ob["id"]))
    else:
        monto, _ = nucleo.extraer_monto(valor_txt)
        if monto is None:
            await responder(update, "Escribe un monto, ej: `800000`")
            return
        if campo == "saldo":
            if ob["tipo"] != "deuda":
                await responder(update, "Esta obligación no tiene saldo (es un pago fijo).")
                return
            # Si el saldo nuevo es mayor que el inicial, el inicial sube para que el progreso tenga sentido
            CON.execute("UPDATE obligaciones SET saldo=?, saldo_inicial=MAX(COALESCE(saldo_inicial,0), ?), "
                        "activa=1 WHERE id=?", (monto, monto, ob["id"]))
        else:
            CON.execute("UPDATE obligaciones SET cuota=? WHERE id=?", (monto, ob["id"]))
    CON.commit()
    await responder(update, "✅ Actualizado.\n\n" + nucleo.texto_deudas(CON, nucleo.ahora_local().date()))


@permitido
async def cmd_nueva_deuda(update, context):
    a = context.args
    uso = ("Uso: `/nueva_deuda <alias> <saldo> <cuota> <mensual|semanal> <día>`\n"
           "Ej: `/nueva_deuda celular 600000 100000 mensual 10`\n"
           "Ej: `/nueva_deuda prima 300000 30000 semanal viernes`")
    if len(a) != 5 or a[3].lower() not in ("mensual", "semanal"):
        await responder(update, uso)
        return
    alias = nucleo.normalizar(a[0])
    saldo, _ = nucleo.extraer_monto(a[1])
    cuota, _ = nucleo.extraer_monto(a[2])
    frecuencia = a[3].lower()
    if frecuencia == "semanal":
        dias = [nucleo.normalizar(d) for d in nucleo.DIAS_SEMANA]
        if nucleo.normalizar(a[4]) not in dias:
            await responder(update, uso)
            return
        dia = dias.index(nucleo.normalizar(a[4]))
    else:
        if not a[4].isdigit():
            await responder(update, uso)
            return
        dia = int(a[4])
    if not saldo or not cuota:
        await responder(update, uso)
        return
    try:
        CON.execute("""INSERT INTO obligaciones (nombre, alias, grupo, tipo, categoria, saldo,
                       saldo_inicial, cuota, frecuencia, dia, orden, creada)
                       VALUES (?,?,?,?,?,?,?,?,?,?,0,?)""",
                    (a[0].capitalize(), alias, alias, "deuda", "Deudas", saldo, saldo, cuota,
                     frecuencia, dia, nucleo.ahora_local().date().isoformat()))
        CON.commit()
    except Exception:
        await responder(update, f"Ya existe una obligación con alias «{md(alias)}».")
        return
    await responder(update, f"✅ Deuda «{md(alias)}» creada. Para pagarla: `{md(alias)} {cuota}`")


@permitido
async def cmd_aprender(update, context):
    if len(context.args) < 2:
        await responder(update, "Uso: `/aprender <palabra> <categoría>`, ej: `/aprender peluqueria Otros`\n"
                                "Categorías: " + ", ".join(config.CATEGORIAS))
        return
    cat = next((c for c in config.CATEGORIAS
                if nucleo.normalizar(c) == nucleo.normalizar(context.args[-1])), None)
    if not cat:
        await responder(update, "Esa categoría no existe. Opciones: " + ", ".join(config.CATEGORIAS))
        return
    palabra = " ".join(context.args[:-1])
    nucleo.aprender_palabra(CON, palabra, categoria=cat)
    await responder(update, f"✅ «{md(palabra)}» → {config.EMOJI[cat]} {cat}")


@permitido
async def cmd_antojo(update, context):
    if not context.args:
        actuales = sorted(nucleo.palabras_antojo(CON))
        await responder(update, "🍬 Palabras de antojo: " + ", ".join(actuales) +
                                "\n\nAgregar: `/antojo pandebono` · Quitar: `/antojo -pandebono`")
        return
    palabra = context.args[0]
    quitar = palabra.startswith("-")
    nucleo.aprender_palabra(CON, palabra.lstrip("-"), antojo=not quitar)
    await responder(update, f"{'Quitada' if quitar else 'Agregada'}: «{md(palabra.lstrip('-'))}»")


@permitido
async def cmd_categorias(update, context):
    await responder(update, "Categorías: " + " · ".join(f"{config.EMOJI[c]} {c}" for c in config.CATEGORIAS))


@permitido
async def cmd_respaldo(update, context):
    await enviar_respaldo(context, update.effective_chat.id)


# ---------------------------------------------------------------------------
# Tareas programadas
# ---------------------------------------------------------------------------

async def enviar_respaldo(context, chat_id):
    if not chat_id:
        return
    fecha = nucleo.ahora_local().strftime("%Y-%m-%d")
    with tempfile.TemporaryDirectory() as tmp:
        ruta = db.respaldar(CON, os.path.join(tmp, f"finanzas-{fecha}.db"))
        with open(ruta, "rb") as f:
            await context.bot.send_document(chat_id, f, filename=os.path.basename(ruta),
                                            caption="🗄️ Respaldo de la base de datos",
                                            disable_notification=True)


async def tarea_respaldo(context: ContextTypes.DEFAULT_TYPE):
    await enviar_respaldo(context, config.CHAT_GRUPO)


async def tarea_recordatorio(context: ContextTypes.DEFAULT_TYPE):
    ahora = nucleo.ahora_local()
    hoy = ahora.date().isoformat()
    filas = CON.execute("SELECT usuario, COUNT(*) n, SUM(CASE WHEN tipo IN ('gasto','pago') "
                        "THEN monto ELSE 0 END) s FROM movimientos WHERE fecha>=? AND tipo!='cargo' "
                        "GROUP BY usuario", (hoy,)).fetchall()
    total_n = sum(f["n"] for f in filas)
    if total_n == 0:
        txt = ("📝 *¿Registraron todo lo de hoy?*\nHoy no hay nada anotado. "
               "Si gastaron algo (aunque sea un tinto), escríbanlo ahora.")
    else:
        detalle = " · ".join(f"{md(f['usuario'] or '?')} {f['n']}" for f in filas)
        txt = (f"📝 *¿Falta algo de hoy?*\nVan {total_n} movimientos ({detalle}), "
               f"salidas por {pesos(sum(f['s'] or 0 for f in filas))}.\n{linea_libre()}")
    await enviar(context, config.CHAT_GRUPO, txt)


async def tarea_aviso_pagos(context: ContextTypes.DEFAULT_TYPE):
    hoy = nucleo.ahora_local().date()
    for aviso in nucleo.trasladar_atrasos(CON, hoy):
        await enviar(context, config.CHAT_GRUPO, aviso)
    prox = [p for p in nucleo.proximos_pagos(CON, hoy) if p.dias <= config.DIAS_AVISO_PAGO]
    if not prox:
        return
    L = ["⏰ *Pagos próximos*"]
    for p in prox:
        if p.vencido:
            L.append(f"⚠️ {p.obligacion}: {pesos(p.monto)} — vencido desde {nucleo.fecha_corta(p.vence)}")
        elif p.dias == 0:
            L.append(f"🔴 {p.obligacion}: {pesos(p.monto)} — *vence hoy*")
        else:
            L.append(f"🟡 {p.obligacion}: {pesos(p.monto)} — {nucleo.fecha_corta(p.vence)}")
    L.append(f"\n{linea_libre()}\nCuando paguen, escriban por ej. `pago {prox[0].alias}`.")
    await enviar(context, config.CHAT_GRUPO, "\n".join(L))


async def tarea_cierre_semanal(context: ContextTypes.DEFAULT_TYPE):
    ahora = nucleo.ahora_local()
    ini, fin = nucleo.semana_de(ahora.date())
    r = nucleo.resumen(CON, ini, fin)
    ant = nucleo.resumen(CON, ini - timedelta(days=7), ini)
    if config.CHAT_GRUPO:
        await context.bot.send_photo(config.CHAT_GRUPO, graficas.grafica_periodo(CON, r))
    est = nucleo.estado_libre(CON, ahora.date())
    await enviar(context, config.CHAT_GRUPO,
                 nucleo.texto_resumen(r, ant, "Cierre semanal") + "\n\n*Para la semana que viene*\n"
                 + nucleo.texto_libre(est))


async def tarea_resumen_mes(context: ContextTypes.DEFAULT_TYPE):
    ahora = nucleo.ahora_local()
    ini, fin = nucleo.mes_de(ahora.date() - timedelta(days=1))  # el mes que acaba de terminar
    r = nucleo.resumen(CON, ini, fin)
    ant_ini, _ = nucleo.mes_de(ini.date() - timedelta(days=1))
    ant = nucleo.resumen(CON, ant_ini, ini)
    if config.CHAT_GRUPO:
        await context.bot.send_photo(config.CHAT_GRUPO, graficas.grafica_periodo(CON, r))
    await enviar(context, config.CHAT_GRUPO, nucleo.texto_resumen(r, ant, "Resumen del mes"))


# ---------------------------------------------------------------------------

def construir_app(token: str) -> Application:
    app = Application.builder().token(token).build()
    comandos = {
        "start": cmd_ayuda, "ayuda": cmd_ayuda, "help": cmd_ayuda,
        "libre": cmd_libre, "deudas": cmd_deudas, "semana": cmd_semana, "mes": cmd_mes,
        "ultimos": cmd_ultimos, "deshacer": cmd_deshacer, "saldo": cmd_saldo,
        "ingreso": cmd_ingreso, "prestamos": cmd_prestamos,
        "editar": cmd_editar, "nueva_deuda": cmd_nueva_deuda, "aprender": cmd_aprender,
        "antojo": cmd_antojo, "categorias": cmd_categorias, "respaldo": cmd_respaldo,
    }
    app.add_handler(CommandHandler("id", cmd_id))
    for nombre_cmd, fn in comandos.items():
        app.add_handler(CommandHandler(nombre_cmd, fn))
    app.add_handler(CallbackQueryHandler(botones))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, mensaje))

    jq = app.job_queue
    dia_ptb = (config.DIA_CIERRE + 1) % 7  # la librería usa 0=domingo
    jq.run_daily(tarea_recordatorio, config.HORA_RECORDATORIO, name="recordatorio")
    jq.run_daily(tarea_aviso_pagos, config.HORA_AVISO_PAGOS, name="aviso_pagos")
    jq.run_daily(tarea_cierre_semanal, config.HORA_CIERRE, days=(dia_ptb,), name="cierre")
    jq.run_monthly(tarea_resumen_mes, config.HORA_RESUMEN_MES, day=1, name="resumen_mes")
    jq.run_daily(tarea_respaldo, config.HORA_RESPALDO, name="respaldo")
    return app


def main():
    global CON
    if not config.TOKEN:
        raise SystemExit("Falta TELEGRAM_TOKEN en el archivo .env (mira el README).")
    CON = db.conectar(config.RUTA_DB)
    for aviso in nucleo.trasladar_atrasos(CON, nucleo.ahora_local().date()):
        log.info(aviso)
    if not config.USUARIOS_PERMITIDOS:
        log.warning("USUARIOS_PERMITIDOS está vacío: el bot solo responderá a /id.")
    app = construir_app(config.TOKEN)
    log.info("Bot en marcha. Ctrl+C para detener.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
