"""Gráficas en imagen PNG para los cierres."""
import io
from datetime import timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import nucleo  # noqa: E402

TINTA = "#1f2937"
SUAVE = "#6b7280"
REJILLA = "#e5e7eb"
AZUL = "#2563eb"
NARANJA = "#ea580c"
GRIS = "#9ca3af"


def _miles(v, _=None):
    return f"${v/1000:,.0f}k".replace(",", ".") if v < 1_000_000 else f"${v/1_000_000:.1f}M"


def grafica_periodo(con, resumen, semanas_atras: int = 6) -> io.BytesIO:
    """Izquierda: salidas por categoría. Derecha: antojos de las últimas semanas."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.6), dpi=150,
                                   gridspec_kw={"width_ratios": [1.25, 1]})
    fig.patch.set_facecolor("white")

    cats = sorted(resumen.por_categoria.items(), key=lambda kv: kv[1])
    if cats:
        nombres = [c for c, _ in cats]
        valores = [v for _, v in cats]
        colores = [NARANJA if c in ("Deudas", "Arriendo") else AZUL for c in nombres]
        barras = ax1.barh(nombres, valores, color=colores, height=0.62)
        for b, v in zip(barras, valores):
            ax1.text(b.get_width(), b.get_y() + b.get_height() / 2, "  " + _miles(v),
                     va="center", fontsize=9, color=TINTA)
        ax1.set_xlim(0, max(valores) * 1.28)
    else:
        ax1.text(0.5, 0.5, "Sin salidas", ha="center", va="center", color=SUAVE,
                 transform=ax1.transAxes)
    ax1.set_title("¿En qué se fue la plata?", loc="left", fontsize=12,
                  color=TINTA, fontweight="bold")
    ax1.set_xlabel("naranja = deudas y arriendo  ·  azul = gastos del día a día",
                   fontsize=8, color=SUAVE, labelpad=8)

    # Antojos por semana
    etiquetas, totales = [], []
    inicio_actual, _ = nucleo.semana_de(resumen.hasta.date() - timedelta(days=1))
    for i in range(semanas_atras - 1, -1, -1):
        ini = inicio_actual - timedelta(days=7 * i)
        fin = ini + timedelta(days=7)
        fila = con.execute("SELECT COALESCE(SUM(monto),0) s FROM movimientos "
                           "WHERE tipo='gasto' AND antojo=1 AND fecha>=? AND fecha<?",
                           (nucleo.fmt(ini), nucleo.fmt(fin))).fetchone()
        etiquetas.append(f"{ini.day} {nucleo.MESES[ini.month - 1]}")
        totales.append(fila["s"])
    colores = [GRIS] * (len(totales) - 1) + [NARANJA]
    barras = ax2.bar(etiquetas, totales, color=colores, width=0.62)
    for b, v in zip(barras, totales):
        if v:
            ax2.text(b.get_x() + b.get_width() / 2, b.get_height(), _miles(v),
                     ha="center", va="bottom", fontsize=8, color=TINTA)
    ax2.set_title("Antojos por semana", loc="left", fontsize=12,
                  color=TINTA, fontweight="bold")
    ax2.set_ylim(0, (max(totales) or 1) * 1.25)
    ax2.yaxis.set_major_formatter(_miles)

    for ax in (ax1, ax2):
        for lado in ("top", "right", "left"):
            ax.spines[lado].set_visible(False)
        ax.spines["bottom"].set_color(REJILLA)
        ax.tick_params(colors=SUAVE, labelsize=9, length=0)
        ax.grid(axis="x" if ax is ax1 else "y", color=REJILLA, linewidth=0.8)
        ax.set_axisbelow(True)
    ax1.xaxis.set_major_formatter(_miles)
    ax1.tick_params(axis="y", colors=TINTA, labelsize=10)

    fig.tight_layout(w_pad=3)
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return buf
