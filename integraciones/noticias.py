"""Lector de noticias por canales RSS y páginas públicas de comunicados. Solo descarga: no envía ningún dato de la cuenta.

Nivel de confianza (docs/diseno_agente_original.md): 1 oficial, 2 medio, 3 análisis u opinión.
El texto de un canal es un dato ajeno: se limpia, se recorta y nunca se interpreta como instrucción.
"""

import datetime as dt
import html
import re
import unicodedata
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from defusedxml import ElementTree

MAX_BYTES = 10_000_000
MAX_POR_FUENTE = 40
DIAS = 45


@dataclass(frozen=True)
class Canal:
    clave: str
    nombre: str
    nivel: int
    urls: tuple[str, ...]
    formato: str = "rss"


_BANXICO = "https://www.banxico.org.mx"
_PRENSA = f"{_BANXICO}/publicaciones-y-prensa"

CANALES = (
    # Banxico no publica sus comunicados por RSS: se leen las tablas de sus páginas.
    Canal("banxico", "Banxico", 1, (
        f"{_PRENSA}/anuncios-de-las-decisiones-de-politica-monetaria/anuncios-politica-monetaria-t.html",
        f"{_PRENSA}/minutas-de-las-decisiones-de-politica-monetaria/minutas-politica-monetaria-ta.html",
        f"{_PRENSA}/informes-trimestrales/informes-trimestrales-precios.html",
        f"{_PRENSA}/anuncios-de-la-comision-de-cambios/comunicados-comision-cambios-.html",
        f"{_PRENSA}/miscelaneos/comunicados-miscelaneos-comun.html",
    ), "tabla_banxico"),
    Canal("gbm", "GBM, podcast", 3, ("https://anchor.fm/s/faa11cec/podcast/rss",)),
    Canal("fed", "Reserva Federal", 1, ("https://www.federalreserve.gov/feeds/press_monetary.xml",)),
    Canal("bce", "Banco Central Europeo", 1, ("https://www.ecb.europa.eu/rss/press.html",)),
    Canal("expansion", "Expansión", 2, ("https://expansion.mx/rss/mercados",)),
    Canal("financiero", "El Financiero", 2,
          ("https://www.elfinanciero.com.mx/arc/outboundfeeds/rss/category/mercados/?outputType=xml",)),
)


@dataclass(frozen=True)
class NotaLeida:
    fuente: str
    nivel: int
    tipo: str  # apertura, cierre, programa, nota o comunicado (solo fecha, sin hora)
    titulo: str
    resumen: str
    enlace: str
    audio: str | None
    publicada: dt.datetime  # UTC, sin zona


def limpiar(texto: str | None, maximo: int) -> str:
    t = re.sub(r"<[^>]*>", " ", html.unescape(texto or ""))
    t = re.sub(r"https?://\S+", "", html.unescape(t))
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= maximo else t[:maximo].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def _web(url: str | None) -> str | None:
    """Solo enlaces web: descarta `javascript:` y similares."""
    url = (url or "").strip()
    return url if re.match(r"https?://[^\s]+$", url) else None


def _tipo(canal: Canal, titulo: str) -> str:
    if canal.clave != "gbm":
        return "nota"
    t = titulo.upper()
    return "apertura" if t.startswith("THE MORNING") else "cierre" if t.startswith("THE RECAP") else "programa"


_FILA = re.compile(
    r"""class=["']?bmdateview\b[^>]*>(?P<fecha>.*?)</td>\s*"""
    r"""<td[^>]*class=["']?bmtextview\b[^>]*>(?P<texto>.*?)</td>""", re.S | re.I)


def interpretar_banxico(canal: Canal, pagina: bytes, ahora: dt.datetime) -> list[NotaLeida]:
    """Tabla fecha, título y PDF. Si no hay filas, la página cambió y se avisa como falla."""
    filas = list(_FILA.finditer(pagina.decode("latin-1")))
    if not filas:
        raise ValueError("La página de Banxico cambió de formato.")
    notas = []
    for f in filas:
        dia = re.search(r"(\d{2})/(\d{2})/(\d{2})\b", limpiar(f["fecha"], 40))
        enlace = re.search(r"""href=["']?([^"'\s>]+)""", f["texto"], re.I)
        titulo = limpiar(re.split(r"<br|<a\b", f["texto"], maxsplit=1, flags=re.I)[0], 260)
        if not dia or not enlace or not titulo:
            continue
        # Solo hay fecha: se guarda el mediodía de la Ciudad de México (18:00 UTC).
        fecha = dt.datetime(2000 + int(dia[3]), int(dia[2]), int(dia[1]), 18)
        url = _web(urljoin(_BANXICO, enlace[1]).replace("{", "%7B").replace("}", "%7D"))
        if url and ahora - dt.timedelta(days=DIAS) <= fecha <= ahora + dt.timedelta(days=1):
            notas.append(NotaLeida(canal.nombre, canal.nivel, "comunicado", titulo, "", url, None, fecha))
    return notas


def interpretar(canal: Canal, xml: bytes, ahora: dt.datetime) -> list[NotaLeida]:
    if canal.formato == "tabla_banxico":
        return interpretar_banxico(canal, xml, ahora)
    notas = []
    for item in ElementTree.fromstring(xml).iter("item"):
        titulo, enlace = limpiar(item.findtext("title"), 220), _web(item.findtext("link"))
        try:
            fecha = parsedate_to_datetime((item.findtext("pubDate") or "").strip())
        except ValueError:
            continue
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=dt.UTC)
        fecha = fecha.astimezone(dt.UTC).replace(tzinfo=None)
        if not titulo or not enlace or not ahora - dt.timedelta(days=DIAS) <= fecha <= ahora + dt.timedelta(days=1):
            continue
        adjunto = item.find("enclosure")
        audio = _web(adjunto.get("url")) if adjunto is not None and (
            adjunto.get("type") or "").startswith("audio/") else None
        resumen = limpiar(item.findtext("description"), 240)
        notas.append(NotaLeida(canal.nombre, canal.nivel, _tipo(canal, titulo), titulo,
                               "" if resumen == titulo else resumen, enlace, audio, fecha))
    return sorted(notas, key=lambda n: n.publicada, reverse=True)[:MAX_POR_FUENTE]


def descargar(url: str) -> bytes:
    pedido = urllib.request.Request(url, headers={"User-Agent": "MAIA-local/0.1"})
    with urllib.request.urlopen(pedido, timeout=20) as r:
        cuerpo = r.read(MAX_BYTES + 1)
    if len(cuerpo) > MAX_BYTES:
        raise ValueError("El canal es demasiado grande.")
    return cuerpo


def leer_canales(ahora: dt.datetime, bajar: Callable[[str], bytes] = descargar,
                 canales: Sequence[Canal] = CANALES) -> list[tuple[Canal, list[NotaLeida], bool]]:
    """Lee todos a la vez. El último valor dice si se leyeron todas las páginas del canal."""

    def uno(c: Canal):
        notas, completo = [], True
        for url in c.urls:
            try:
                notas += interpretar(c, bajar(url), ahora)
            except Exception:  # red, formato o XML peligroso: se informa, sin detener a los demás
                completo = False
        return c, notas, completo

    with ThreadPoolExecutor(len(canales)) as grupo:
        return list(grupo.map(uno, canales))


# Cómo se menciona cada empresa del catálogo. Se omiten palabras ambiguas («O», «meta»).
ALIAS = {
    "JNJ": ("Johnson & Johnson",), "PG": ("Procter & Gamble", "P&G"), "KO": ("Coca-Cola",),
    "PEP": ("PepsiCo",), "MCD": ("McDonald's", "McDonald’s"), "JPM": ("JPMorgan", "JP Morgan"),
    "MSFT": ("Microsoft",), "GOOGL": ("Alphabet", "Google"), "AAPL": ("Apple",), "NKE": ("Nike",),
    "O": ("Realty Income",), "WALMEX": ("Walmex", "Walmart de México"),
    "KIMBERA": ("Kimberly-Clark",), "FUNO11": ("Fibra Uno", "FUNO"), "ADS": ("Adidas",),
    "ITX": ("Inditex", "Zara", "Oysho"), "MC": ("LVMH", "Dior", "Louis Vuitton", "Sephora"),
}


def _plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c)).lower()


_PATRONES = {k: re.compile("|".join(rf"(?<!\w){re.escape(_plano(a))}(?!\w)" for a in v))
             for k, v in ALIAS.items()}


def menciones(texto: str) -> list[str]:
    plano = _plano(texto)
    return [t for t, p in _PATRONES.items() if p.search(plano)]
