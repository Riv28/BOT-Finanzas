"""Configuración general del bot de finanzas.

Aquí se cambian categorías, palabras clave, horarios y umbrales.
Los datos secretos (token, IDs) van en el archivo .env, nunca aquí.
"""
import os
from datetime import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

# --- Secretos (archivo .env) ---------------------------------------------
TOKEN = os.getenv("TELEGRAM_TOKEN", "")
# IDs de Telegram de las personas que pueden usar el bot, separados por coma.
USUARIOS_PERMITIDOS = {
    int(x) for x in os.getenv("USUARIOS_PERMITIDOS", "").replace(" ", "").split(",") if x
}
# ID del grupo donde llegan recordatorios, cierres y respaldos.
CHAT_GRUPO = int(os.getenv("CHAT_GRUPO", "0") or 0)
RUTA_DB = os.getenv("RUTA_DB", "finanzas.db")

# --- Zona horaria y horarios ----------------------------------------------
ZONA = ZoneInfo("America/Bogota")
HORA_RECORDATORIO = time(21, 0, tzinfo=ZONA)        # recordatorio diario
HORA_AVISO_PAGOS = time(8, 0, tzinfo=ZONA)          # aviso de pagos próximos
DIA_CIERRE = 6                                      # 0=lunes ... 6=domingo
HORA_CIERRE = time(18, 0, tzinfo=ZONA)              # cierre semanal
HORA_RESUMEN_MES = time(9, 0, tzinfo=ZONA)          # día 1 de cada mes
HORA_RESPALDO = time(23, 30, tzinfo=ZONA)           # copia de la base de datos
DIAS_AVISO_PAGO = 2                                 # avisar N días antes

# --- Medición ---------------------------------------------------------------
UMBRAL_PEQUENO = 10_000      # gastos por debajo de esto cuentan como "pequeños"
DIAS_PRESTAMO_VIEJO = 30     # en el cierre semanal se recuerdan préstamos de más de esto
MONEDA = "COP"

CATEGORIAS = [
    "Mercado", "Arriendo", "Deudas", "Suscripciones", "Anya",
    "Viajes", "Ocio", "Transporte", "Otros",
]

EMOJI = {
    "Mercado": "🛒", "Arriendo": "🏠", "Deudas": "💳", "Suscripciones": "📱",
    "Anya": "🐾", "Viajes": "✈️", "Ocio": "🎉", "Transporte": "🚌", "Otros": "📦",
}

# Palabras con las que el bot adivina la categoría (se pueden añadir más
# desde Telegram con /aprender). Van sin tildes y en minúscula.
PALABRAS_CATEGORIA = {
    "Mercado": ["mercado", "d1", "ara", "exito", "olimpica", "jumbo", "carulla",
                "tienda", "verduras", "fruta", "frutas", "huevos", "leche", "pan",
                "arroz", "carne", "pollo", "aseo", "jabon", "papel", "supermercado",
                "drogueria"],
    "Arriendo": ["arriendo"],
    "Deudas": ["cuota", "abono"],
    "Suscripciones": ["netflix", "spotify", "plan", "celular", "datos", "recarga",
                      "disney", "prime", "youtube", "icloud", "suscripcion", "hbo",
                      "max", "crunchyroll"],
    "Anya": ["anya", "veterinario", "vet", "concentrado", "purina", "juguete",
             "arena", "vacuna", "desparasitante", "peluqueria canina"],
    "Viajes": ["viaje", "hotel", "tiquete", "tiquetes", "hostal", "airbnb", "flota"],
    "Ocio": ["cine", "salida", "cerveza", "trago", "rumba", "restaurante", "pizza",
             "hamburguesa", "helado", "juego", "comida", "almuerzo", "domicilio",
             "rappi", "gomitas", "cafe", "tinto", "energizante", "monster",
             "vive100", "redbull", "speed", "dulces", "dulce", "chocolatina",
             "snack", "snacks", "papas", "galletas", "empanada"],
    "Transporte": ["bus", "transmilenio", "tm", "sitp", "taxi", "uber", "didi",
                   "indriver", "cabify", "gasolina", "pasaje", "tullave", "moto",
                   "parqueadero", "metro"],
}

# Antojos: los verdaderos gastos hormiga, sin importar el monto.
PALABRAS_ANTOJO = [
    "gomitas", "cafe", "tinto", "energizante", "monster", "vive100", "redbull",
    "speed", "dulces", "dulce", "chocolatina", "snack", "snacks", "papas",
    "galletas", "gaseosa", "cocacola",
]
# Si el gasto es de Anya (ej. "snacks anya") no cuenta como antojo de ustedes.
CATEGORIAS_SIN_ANTOJO = {"Anya", "Mercado"}
