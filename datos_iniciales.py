"""Obligaciones con las que arranca la base de datos.

⚠️ Estos son DATOS DE EJEMPLO. Cámbienlos por sus propias deudas y pagos fijos
antes de arrancar el bot por primera vez. Si los cambian después, el bot aplica
los cambios al reiniciarse (sin borrar los pagos que ya registraron).
También se pueden ajustar desde Telegram con /editar y /nueva_deuda.

frecuencia: "mensual" -> dia = día del mes (1-31)
            "semanal" -> dia = día de la semana (0=lunes ... 6=domingo)
tipo:       "deuda"      -> tiene saldo que baja con cada pago
            "recurrente" -> se paga cada periodo, no tiene saldo (ej. arriendo)
grupo:      obligaciones con el mismo grupo se pagan juntas: con un atrasado en
            el grupo "arriendo", al escribir «arriendo 1500000» primero se cubre
            lo atrasado y luego el mes.
alias:      la palabra con la que se paga en el chat («tarjeta 150000»).
"""

OBLIGACIONES = [
    {
        "nombre": "Arriendo",
        "alias": "arriendo",
        "grupo": "arriendo",
        "tipo": "recurrente",
        "categoria": "Arriendo",
        "saldo": None,
        "cuota": 1_200_000,
        "frecuencia": "mensual",
        "dia": 5,
        "orden": 1,
    },
    # Ejemplo de algo atrasado que se paga junto con el arriendo:
    # {
    #     "nombre": "Arriendo atrasado",
    #     "alias": "atrasado",
    #     "grupo": "arriendo",
    #     "tipo": "deuda",
    #     "categoria": "Arriendo",
    #     "saldo": 300_000,
    #     "cuota": 300_000,
    #     "frecuencia": "mensual",
    #     "dia": 5,
    #     "orden": 0,
    # },
    {
        "nombre": "Tarjeta de crédito",
        "alias": "tarjeta",
        "grupo": "tarjeta",
        "tipo": "deuda",
        "categoria": "Deudas",
        "saldo": 1_500_000,
        "cuota": 200_000,
        "frecuencia": "mensual",
        "dia": 15,
        "orden": 0,
    },
    {
        "nombre": "Préstamo familiar",
        "alias": "familiar",
        "grupo": "familiar",
        "tipo": "deuda",
        "categoria": "Deudas",
        "saldo": 600_000,
        "cuota": 50_000,
        "frecuencia": "semanal",
        "dia": 0,                  # lunes
        "orden": 0,
    },
]
