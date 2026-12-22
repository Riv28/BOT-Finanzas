# Bot de finanzas en pareja 💸

Un bot de Telegram para llevar las cuentas del hogar entre dos personas, escribiendo en un chat como si le hablaran a alguien:

```
8000 gomitas          → gasto en Ocio, marcado como antojo 🍬
+400000 diseño logo   → ingreso
tarjeta 150k          → pago de la tarjeta (baja el saldo de la deuda)
presté 50k a Juan     → Juan queda debiendo 50.000
```

Lo hicimos porque nuestros ingresos son irregulares (una semana entran 100 mil, otra un millón), casi todo se va en deudas y sentíamos que se nos escapaba la plata en gastos pequeños. Todo está pensado para pesos colombianos y en español.

![Gráfica del cierre semanal](docs/grafica-ejemplo.png)

---

## Qué hace

**Registro en lenguaje natural**
- Entiende montos como `8000`, `8.000`, `8k`, `8 mil`, `5 lucas`, `1.2M`, `2 palos`, `1'180.000`.
- Adivina la categoría por palabras clave. Si no la reconoce, pregunta con botones y **aprende** la palabra para la próxima.
- Cada movimiento guarda quién lo registró, y trae un botón para deshacerlo.

**Gastos hormiga**
- **Antojos 🍬**: gomitas, café, energizantes, dulces… sin importar el monto.
- **Pequeños 🪙**: todo gasto menor a $10.000.

**Deudas y pagos fijos como eje central**
- Cada deuda tiene saldo, cuota y día de pago (mensual o semanal). Al pagar, el saldo baja solo y se ve el progreso.
- Pagos recurrentes (arriendo) con aviso antes del vencimiento. Si un mes no se completa, lo que faltó pasa solo a "atrasado".

**Ingresos irregulares: "apartar primero"**
- Cada vez que entra plata, el bot dice cuánto apartar para lo que se vence pronto y cuánto queda **libre** para gastar.

**Préstamos con personas**
- `presté 50k a Juan` · `Juan devolvió 20k` · `Laura me prestó 30k` · `le devolví 30k a Laura`.
- No cuentan como gasto ni ingreso, pero sí afectan la plata disponible. Recordatorio de préstamos de más de 30 días.

**Lo que manda solo**
- Aviso de pagos próximos (8 a.m.) y recordatorio para registrar los gastos del día (9 p.m.).
- **Cierre semanal** el domingo a las 6 p.m.: en qué se fue la plata, antojos vs. la semana anterior, cuánto bajaron las deudas, préstamos y qué apartar para la semana siguiente.
- Resumen mensual con gráfica, y respaldo diario de la base de datos al grupo.

---

## Cómo está hecho

| Pieza | Herramienta |
|---|---|
| Lenguaje | Python 3.12+ |
| Telegram | [python-telegram-bot](https://python-telegram-bot.org/) 21 (con `job-queue` para las tareas programadas) |
| Base de datos | SQLite: un solo archivo, `finanzas.db` |
| Gráficas | matplotlib |
| Servidor 24/7 | Una máquina *Always Free* de Oracle Cloud con Ubuntu, corriendo el bot como servicio de systemd |

El código está separado para que la lógica se pueda probar sin Telegram:

| Archivo | Para qué |
|---|---|
| `bot.py` | Conexión con Telegram: mensajes, comandos, botones y tareas programadas |
| `nucleo.py` | Toda la lógica: leer montos, categorías, deudas, préstamos, plata libre, resúmenes |
| `db.py` | Esquema de la base de datos, migraciones y sincronización con `datos_iniciales.py` |
| `graficas.py` | Gráficas de los cierres |
| `config.py` | Categorías, palabras clave, horarios y umbrales: **aquí se personaliza** |
| `datos_iniciales.py` | Deudas y pagos fijos con los que arranca (trae datos de ejemplo) |
| `pruebas.py` | Pruebas automáticas: `python pruebas.py` |
| `iniciar.bat` | Arranca el bot en Windows (crea el entorno de Python la primera vez) |
| `subir_al_servidor.bat` | Sube el código al servidor sin tocar la base de datos de la nube |
| `estado_servidor.bat` | Muestra si el bot corre en el servidor y sus últimos mensajes |
| `instalar_servidor.sh` | Lo ejecuta el servidor: instala dependencias y crea el servicio |
| `consolidar_db.py` | Deja la base de datos completa en un archivo antes de copiarla |

El bot lo diseñamos y programamos conversando con Claude (de Anthropic): primero definimos qué queríamos medir y cómo, y después se fue construyendo y probando por partes.

---

## Montar el tuyo

### 1. Crear el bot en Telegram
1. Háblale a **@BotFather**, envía `/newbot` y guarda el **token** que te da. No lo compartas.
2. Envía `/setprivacy` → elige tu bot → **Disable**. Sin esto, el bot no lee los mensajes normales del grupo.
3. Opcional: `/setcommands` y pega la lista de comandos del final de este archivo.

### 2. Configurar
1. Instala Python 3.12 o superior (en Windows, marca *"Add python.exe to PATH"*).
2. Copia `.env.example` como `.env` y pega el token.
3. Cambia `datos_iniciales.py` por tus deudas y pagos fijos.
4. Revisa `config.py`: categorías, palabras clave, horarios. Ojo: la categoría **Anya** es para nuestra mascota; cámbiala por la tuya o quítala (también aparece en `nucleo.py`, en `adivinar_categoria`).

### 3. Arrancar
- **Windows:** doble clic en `iniciar.bat`.
- **Linux/Mac:** `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python bot.py`

### 4. Darse acceso
Por seguridad el bot no responde a nadie hasta que se configura:
1. Cada persona le escribe `/id` al bot y anota su número.
2. Crea un grupo con las dos personas y el bot, y escribe `/id` ahí (empieza con `-100`).
3. Pon los IDs en `USUARIOS_PERMITIDOS` (separados por coma) y el del grupo en `CHAT_GRUPO`, dentro de `.env`. Reinicia el bot.
4. En el chat: `/saldo 350000` con la plata que tienen hoy entre todas las cuentas.

### 5. Dejarlo encendido 24/7 (opcional)
1. Crea una cuenta en [Oracle Cloud Free Tier](https://www.oracle.com/cloud/free/).
2. Crea una instancia con **Ubuntu 24.04**, forma *Always Free* (Ampere A1 o AMD E2.1.Micro), en una **subred pública** con IP pública. Descarga la llave privada y ponla en la carpeta del proyecto.
3. Cierra el bot en tu PC y ejecuta `subir_al_servidor.bat` (pide la IP pública y encuentra la llave sola).

> Oracle puede reclamar máquinas gratuitas que estén casi sin uso durante 7 días. Si pasa, el respaldo diario está en el grupo de Telegram: crea otra máquina, pon el respaldo como `finanzas.db` y vuelve a subir.

---

## Comandos

```
ayuda - Cómo usar el bot
libre - Cuánto pueden gastar y qué apartar
prestamos - Quién les debe y a quién le deben
deudas - Saldos y progreso de las deudas
semana - Resumen de la semana hasta hoy
mes - Resumen del mes con gráfica
ultimos - Últimos movimientos
deshacer - Borrar mi último movimiento
ingreso - Registrar plata que entró
saldo - Fijar o corregir la plata disponible
editar - Cambiar saldo, cuota, día o nombre de una deuda
nueva_deuda - Agregar una deuda
aprender - Enseñar una palabra y su categoría
antojo - Ver o marcar palabras de antojo
categorias - Ver categorías
respaldo - Recibir copia de la base de datos
id - Ver mi ID de Telegram
```

## Pruebas

```
python pruebas.py
```

Prueban la lectura de montos y frases, categorías, antojos, deudas, el arriendo atrasado, la plata libre, préstamos, cierres semanales y la sincronización de `datos_iniciales.py`.

## Privacidad

El `.gitignore` deja por fuera el token (`.env`), la llave del servidor (`*.key`), la IP (`servidor.txt`) y la base de datos (`*.db`), que tiene todos sus movimientos. Antes de subir tu copia a GitHub, revisa que ninguno de esos archivos aparezca.
