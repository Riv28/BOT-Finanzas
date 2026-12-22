"""Pruebas de la lógica del bot. Correr con:  python pruebas.py"""
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime

import copy

import datos_iniciales
import db
import nucleo

U1, U2 = (1, "Persona 1"), (2, "Persona 2")

# Las pruebas usan sus propios datos fijos, así editar datos_iniciales.py no las rompe.
def _ob(nombre, alias, grupo, tipo, categoria, saldo, cuota, frecuencia, dia, orden=0):
    return dict(nombre=nombre, alias=alias, grupo=grupo, tipo=tipo, categoria=categoria,
                saldo=saldo, cuota=cuota, frecuencia=frecuencia, dia=dia, orden=orden)


DATOS_PRUEBA = [
    _ob("Arriendo atrasado", "atrasado", "arriendo", "deuda", "Arriendo", 380_000, 380_000, "mensual", 5, 0),
    _ob("Arriendo", "arriendo", "arriendo", "recurrente", "Arriendo", None, 1_180_000, "mensual", 5, 1),
    _ob("Préstamo tío", "tio", "tio", "deuda", "Deudas", 1_000_000, 50_000, "semanal", 0),
    _ob("Tarjeta de crédito", "tarjeta", "tarjeta", "deuda", "Deudas", 1_000_000, 150_000, "mensual", 15),
    _ob("Colchón", "colchon", "colchon", "deuda", "Deudas", 2_000_000, 250_000, "mensual", 20),
]
datos_iniciales.OBLIGACIONES = DATOS_PRUEBA


def nueva_db(hoy=date(2026, 11, 2)):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(db.ESQUEMA)
    db._sembrar(con, hoy)
    return con


def ob(con, alias):
    return con.execute("SELECT * FROM obligaciones WHERE alias=?", (alias,)).fetchone()


class Montos(unittest.TestCase):
    def test_formatos(self):
        casos = {
            "8000 gomitas": 8000, "8.000 gomitas": 8000, "8k gomitas": 8000,
            "gaste 12 mil en uber": 12000, "1'180.000 arriendo": 1_180_000,
            "+1.2M trabajo": 1_200_000, "2 palos colchon": 2_000_000,
            "5 lucas tinto": 5000, "$25.500 mercado": 25500, "1,5k chicle": 1500,
        }
        for texto, esperado in casos.items():
            self.assertEqual(nucleo.extraer_monto(texto)[0], esperado, texto)

    def test_descripcion_limpia(self):
        self.assertEqual(nucleo.extraer_monto("8000 gomitas")[1], "gomitas")


class Interpretacion(unittest.TestCase):
    def setUp(self):
        self.con = nueva_db()

    def test_tipos(self):
        i = nucleo.interpretar
        self.assertEqual(i(self.con, "8000 gomitas").tipo, "gasto")
        self.assertEqual(i(self.con, "+300000 diseño").tipo, "ingreso")
        self.assertEqual(i(self.con, "me pagaron 200k").tipo, "ingreso")
        self.assertEqual(i(self.con, "nos vemos a las 5").tipo, "nada")
        self.assertEqual(i(self.con, "hola amor").tipo, "nada")
        p = i(self.con, "pago tío 50000")
        self.assertEqual((p.tipo, p.grupo, p.monto), ("pago", "tio", 50000))
        p = i(self.con, "arriendo atrasado 380000")
        self.assertEqual((p.tipo, p.alias), ("pago", "atrasado"))
        p = i(self.con, "Colchón 250k")
        self.assertEqual((p.tipo, p.grupo), ("pago", "colchon"))

    def test_ingresos_naturales(self):
        ingresos = {"+100000 pago diseño": "pago diseno", "me pagaron 100k": "",
                    "hoy recibí 100k de un pago": "pago", "llegaron 100k": "",
                    "me consignaron 100000 del cliente": "cliente",
                    "nos transfirieron 200k": "", "quincena 900000": "quincena",
                    "ingreso 100k freelance": "freelance"}
        for texto, desc in ingresos.items():
            i = nucleo.interpretar(self.con, texto)
            self.assertEqual((i.tipo, i.descripcion), ("ingreso", desc), texto)
        # que contengan esas letras no los vuelve ingresos
        for texto in ["10000 taxi al centro", "5000 recibo de luz", "8000 gomitas"]:
            self.assertEqual(nucleo.interpretar(self.con, texto).tipo, "gasto", texto)
        self.assertEqual(nucleo.interpretar(self.con, "pago tio 50000").tipo, "pago")

    def test_categorias_y_antojos(self):
        c = self.con
        casos = [("8000 gomitas", "Ocio", True), ("4500 tinto", "Ocio", True),
                 ("6000 monster", "Ocio", True), ("15000 concentrado anya", "Anya", False),
                 ("5000 snacks anya", "Anya", False), ("30000 mercado d1", "Mercado", False),
                 ("2950 transmilenio", "Transporte", False), ("39900 netflix", "Suscripciones", False)]
        for texto, cat, antojo in casos:
            intento = nucleo.interpretar(c, texto)
            _, cat_r, antojo_r, _ = nucleo.registrar_gasto(c, datetime(2026, 11, 2, 12), intento.monto,
                                                           intento.descripcion, *U1)
            self.assertEqual((cat_r, antojo_r), (cat, antojo), texto)

    def test_aprende_categoria(self):
        c = self.con
        mov, cat, _, desconocida = nucleo.registrar_gasto(c, datetime(2026, 11, 2, 12), 20000,
                                                          "peluqueria", *U1)
        self.assertTrue(desconocida)
        self.assertEqual(cat, "Otros")
        nucleo.cambiar_categoria(c, mov, "Ocio")
        self.assertEqual(nucleo.adivinar_categoria(c, "peluqueria juan"), "Ocio")


class Obligaciones(unittest.TestCase):
    def setUp(self):
        self.con = nueva_db()
        self.ahora = datetime(2026, 11, 2, 10)

    def pagar(self, texto, ahora=None):
        return nucleo.registrar_pago(self.con, ahora or self.ahora,
                                     nucleo.interpretar(self.con, texto), *U1)

    def test_arriendo_cubre_primero_atrasado(self):
        res = self.pagar("arriendo 1560000")
        self.assertEqual(res[0], ("Arriendo atrasado", 380_000, 0))
        self.assertEqual(res[1], ("Arriendo", 1_180_000, None))
        self.assertEqual(nucleo.pendiente_ciclo(self.con, ob(self.con, "arriendo"), self.ahora.date())[0], 0)

    def test_arriendo_parcial(self):
        res = self.pagar("arriendo 500000")
        self.assertEqual(res, [("Arriendo atrasado", 380_000, 0), ("Arriendo", 120_000, None)])

    def test_pago_sin_monto_usa_cuota(self):
        res = self.pagar("pago tio")
        self.assertEqual(res, [("Préstamo tío", 50_000, 950_000)])
        # segunda vez en la misma semana: ya está al día
        self.assertIsInstance(self.pagar("pago tio"), str)

    def test_abono_extra_a_deuda(self):
        res = self.pagar("tarjeta 400000")
        self.assertEqual(res, [("Tarjeta de crédito", 400_000, 600_000)])

    def test_deshacer_restaura_saldo(self):
        self.pagar("arriendo 1560000")
        nucleo.deshacer_ultimo(self.con, U1[0])
        self.assertEqual(ob(self.con, "atrasado")["saldo"], 380_000)
        self.assertEqual(self.con.execute("SELECT COUNT(*) n FROM movimientos").fetchone()["n"], 0)

    def test_proximos_y_reserva(self):
        prox = {p.alias: p for p in nucleo.proximos_pagos(self.con, date(2026, 11, 2))}
        self.assertEqual(prox["tio"].monto, 50_000)            # lunes 2 nov, hoy
        self.assertEqual(prox["tio"].dias, 0)
        self.assertEqual(prox["atrasado"].reservar, 380_000)   # vence 5 nov
        self.assertEqual(prox["arriendo"].reservar, 1_180_000)
        self.assertEqual(prox["tarjeta"].dias, 13)
        self.assertEqual(prox["tarjeta"].reservar, 81_000)     # 150k*7/13 redondeado
        # tras pagar el tío, el próximo es el lunes siguiente
        self.pagar("tio 50000")
        prox = {p.alias: p for p in nucleo.proximos_pagos(self.con, date(2026, 11, 2))}
        self.assertEqual(prox["tio"].vence, date(2026, 11, 9))

    def test_traslado_de_atraso(self):
        # en noviembre solo pagan 1.000.000 del arriendo del mes
        self.pagar("atrasado 380000", datetime(2026, 11, 4))
        self.pagar("arriendo 1000000", datetime(2026, 11, 5))
        self.assertEqual(nucleo.trasladar_atrasos(self.con, date(2026, 11, 20)), [])
        avisos = nucleo.trasladar_atrasos(self.con, date(2026, 12, 1))
        self.assertEqual(len(avisos), 1)
        atrasado = ob(self.con, "atrasado")
        self.assertEqual((atrasado["saldo"], atrasado["cuota"]), (180_000, 180_000))
        # no se repite
        self.assertEqual(nucleo.trasladar_atrasos(self.con, date(2026, 12, 2)), [])
        # octubre (antes del bot) nunca se trasladó
        self.assertEqual(nucleo.deuda_total(self.con), 180_000 + 1_000_000 + 1_000_000 + 2_000_000)

    def test_libre(self):
        c = self.con
        nucleo.fijar_saldo(c, 0)
        nucleo.registrar_ingreso(c, self.ahora, 2_000_000, "trabajo", *U2)
        est = nucleo.estado_libre(c, self.ahora.date())
        # apartar: tío 50k + atrasado 380k + arriendo 1.18M + tarjeta 81k + colchón 250k*7/18
        self.assertEqual(est.disponible, 2_000_000)
        self.assertEqual(est.reservar, 50_000 + 380_000 + 1_180_000 + 81_000 + 98_000)
        self.assertEqual(est.libre, 2_000_000 - est.reservar)


class Resumenes(unittest.TestCase):
    def test_cierre_semanal(self):
        c = nueva_db()
        d = lambda dia, h=12: datetime(2026, 11, dia, h)
        nucleo.fijar_saldo(c, 100_000)
        nucleo.registrar_ingreso(c, d(2), 600_000, "trabajo", *U1)
        for dia, texto, u in [(2, "8000 gomitas", U1), (3, "4500 tinto", U2), (3, "6000 monster", U1),
                              (4, "45000 mercado d1", U2), (4, "3000 bolsa", U2), (5, "9000 gomitas", U2),
                              (6, "20000 peluqueria", U1), (7, "15000 peluqueria", U2)]:
            i = nucleo.interpretar(c, texto)
            nucleo.registrar_gasto(c, d(dia), i.monto, i.descripcion, *u)
        nucleo.registrar_pago(c, d(2), nucleo.interpretar(c, "tio 50000"), *U1)
        r = nucleo.resumen(c, *nucleo.semana_de(date(2026, 11, 8)))
        self.assertEqual(r.ingresos, 600_000)
        self.assertEqual(r.antojos_n, 4)
        self.assertEqual(r.antojos_total, 27_500)
        self.assertEqual(r.antojos_top[0][0], "gomitas")
        self.assertEqual(r.pequenos_n, 5)
        self.assertEqual(r.deuda_inicio - r.deuda_fin, 50_000)
        self.assertEqual(nucleo.sugerir_categorias(r.otros), ["peluqueria"])
        texto = nucleo.texto_resumen(r, None, "Cierre semanal")
        self.assertIn("Bajaron $50.000", texto)
        print("\n" + texto + "\n")
        print(nucleo.texto_libre(nucleo.estado_libre(c, date(2026, 11, 8))) + "\n")
        print(nucleo.texto_deudas(c, date(2026, 11, 8)) + "\n")

        import graficas
        img = graficas.grafica_periodo(c, r)
        ruta = os.path.join(os.environ.get("SALIDA_PRUEBAS", tempfile.gettempdir()), "grafica_prueba.png")
        with open(ruta, "wb") as f:
            f.write(img.read())
        print("Gráfica de prueba:", ruta)


class Sincronizacion(unittest.TestCase):
    def test_cambios_en_archivo_se_aplican(self):
        con = nueva_db()
        # pagan al tío por el bot y luego cambian el día del arriendo en el archivo
        nucleo.registrar_pago(con, datetime(2026, 11, 2, 9), nucleo.interpretar(con, "tio 50000"), *U1)
        original = copy.deepcopy(datos_iniciales.OBLIGACIONES)
        try:
            for o in datos_iniciales.OBLIGACIONES:
                if o["grupo"] == "arriendo":
                    o["dia"] = 9
                if o["alias"] == "tio":
                    o["saldo"] = 800_000
            cambios = db.sincronizar_datos_iniciales(con)
            self.assertEqual(len(cambios), 3)
            self.assertEqual(ob(con, "arriendo")["dia"], 9)
            self.assertEqual(ob(con, "atrasado")["dia"], 9)
            self.assertEqual(ob(con, "tio")["saldo"], 800_000)
            self.assertEqual(ob(con, "tio")["saldo_inicial"], 1_000_000)
            # sin cambios nuevos en el archivo, /editar no se pisa al reiniciar
            con.execute("UPDATE obligaciones SET dia=12 WHERE alias='tarjeta'")
            self.assertEqual(db.sincronizar_datos_iniciales(con), [])
            self.assertEqual(ob(con, "tarjeta")["dia"], 12)
        finally:
            datos_iniciales.OBLIGACIONES[:] = original


class Prestamos(unittest.TestCase):
    def setUp(self):
        self.con = nueva_db()

    def hacer(self, texto, dia=5):
        i = nucleo.interpretar(self.con, texto)
        self.assertEqual(i.tipo, "prestamo", texto)
        return nucleo.registrar_prestamo(self.con, datetime(2026, 11, dia, 12), i, *U1)

    def test_ciclo_completo_y_disponible(self):
        nucleo.fijar_saldo(self.con, 100_000)
        self.hacer("presté 50k a Juan")
        self.hacer("presté 10 mil más a juan")
        self.assertEqual(nucleo.saldo_persona(self.con, "juan"), 60_000)
        self.assertEqual(nucleo.disponible(self.con), 40_000)
        self.hacer("Juan devolvió 20k")
        _, _, monto, saldo = self.hacer("Juan pagó todo")
        self.assertEqual((monto, saldo), (40_000, 0))
        self.assertEqual(nucleo.disponible(self.con), 100_000)
        self.hacer("Laura me prestó 30k")
        self.assertEqual(nucleo.disponible(self.con), 130_000)
        self.hacer("le devolví 10k a Laura")
        self.assertEqual(nucleo.saldo_persona(self.con, "laura"), -20_000)
        # préstamos no son gastos ni ingresos
        r = nucleo.resumen(self.con, *nucleo.semana_de(date(2026, 11, 5)))
        self.assertEqual((r.gastos, r.ingresos), (0, 0))
        self.assertEqual((r.prestado, r.cobrado, r.pedido, r.devuelto),
                         (60_000, 60_000, 30_000, 10_000))
        self.assertEqual((r.por_cobrar, r.por_devolver), (0, 20_000))

    def test_validaciones(self):
        self.assertIsInstance(self.hacer("Pedro devolvió 5k"), str)       # Pedro no debía
        self.hacer("presté 20k a Pedro")
        self.assertIsInstance(self.hacer("Pedro devolvió 50k"), str)      # más de lo que debe
        self.assertEqual(nucleo.interpretar(self.con, "presté 20k").tipo, "prestamo_sin_nombre")
        self.assertEqual(nucleo.interpretar(self.con, "le presté a juan").tipo, "prestamo_sin_monto")

    def test_no_se_confunde(self):
        i = nucleo.interpretar
        self.assertEqual(i(self.con, "pago tio 50000").tipo, "pago")
        self.assertEqual(i(self.con, "nos devolvieron 20k").tipo, "ingreso")
        self.assertEqual(i(self.con, "me pagaron 100k").tipo, "ingreso")
        # "Ana pagó 20k" sin préstamo pendiente no es devolución
        self.assertNotEqual(i(self.con, "Ana pagó 20k").tipo, "prestamo")

    def test_nombres(self):
        self.hacer("le prestamos 20k a la tía Rosa")
        _, nombre, _, saldo = self.hacer("me devolvio 5k rosa")
        self.assertEqual((nombre, saldo), ("Tía Rosa", 15_000))

    def test_deshacer(self):
        self.hacer("presté 50k a Juan")
        nucleo.deshacer_ultimo(self.con, U1[0])
        self.assertEqual(nucleo.saldo_persona(self.con, "juan"), 0)

    def test_recordatorio_viejos(self):
        self.hacer("presté 30k a Juan", dia=1)
        r = nucleo.resumen(self.con, datetime(2026, 12, 7), datetime(2026, 12, 14))
        self.assertEqual([s.nombre for s in r.viejos], ["Juan"])
        self.assertIn("Recuerden cobrarle a Juan", nucleo.texto_resumen(r, None, "Cierre"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
