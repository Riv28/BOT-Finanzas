"""Pasa los cambios pendientes del archivo -wal al finanzas.db principal.

Se usa antes de copiar la base de datos, para que la copia quede completa.
Uso: python consolidar_db.py
"""
import os
import sqlite3
import sys

ruta = sys.argv[1] if len(sys.argv) > 1 else "finanzas.db"
if not os.path.exists(ruta):
    print("No hay base de datos todavía:", ruta)
    sys.exit(0)
con = sqlite3.connect(ruta)
con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
n = con.execute("SELECT COUNT(*) FROM movimientos").fetchone()[0]
con.close()
print(f"Base de datos lista ({n} movimientos).")
