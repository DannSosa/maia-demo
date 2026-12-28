"""Indicadores oficiales de Banxico, por sus canales públicos (no piden clave)."""

import datetime as dt
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal

from defusedxml import ElementTree

from .noticias import descargar

URL = "https://www.banxico.org.mx/rsscb/rss?BMXC_canal={}&BMXC_idioma=es"
_VALOR = "{http://staging.bis.org/rss-cb/1.0/}value"
_TITULO = "{http://purl.org/rss/1.0/}title"

# clave: (canal, nombre, unidad, mínimo y máximo creíbles, término del glosario)
INDICADORES = {
    "fix": ("fix", "Dólar FIX", "pesos", (5, 60), "fix"),
    "euro": ("euro", "Euro", "pesos", (5, 80), None),
    "tasa_objetivo": ("tasObj", "Tasa objetivo", "pct", (0, 40), "tasa_objetivo"),
    "tiie28": ("tiie", "TIIE a 28 días", "pct", (0, 50), "tiie"),
    "cetes28": ("cetes", "CETES a 28 días", "pct", (0, 50), "cetes"),
    "udi": ("udis", "UDI", "pesos", (5, 30), "udi"),
}


@dataclass(frozen=True)
class Lectura:
    clave: str
    fecha: dt.date
    valor: Decimal


def interpretar(clave: str, xml: bytes) -> Lectura:
    raiz = ElementTree.fromstring(xml)
    valor = Decimal(next(raiz.iter(_VALOR)).text.strip().replace(",", ""))
    titulos = [t.text or "" for t in raiz.iter(_TITULO)]
    fecha = dt.date.fromisoformat(re.search(r"\d{4}-\d{2}-\d{2}", titulos[-1])[0])
    minimo, maximo = INDICADORES[clave][3]
    if not minimo <= valor <= maximo:
        raise ValueError(f"{clave}: {valor} está fuera de lo creíble.")
    return Lectura(clave, fecha, valor)


def leer_indicadores(bajar: Callable[[str], bytes] = descargar) -> list[Lectura]:
    """Omite el indicador que falle; en pantalla queda el último dato, con su fecha."""

    def uno(clave: str):
        try:
            return interpretar(clave, bajar(URL.format(INDICADORES[clave][0])))
        except Exception:
            return None

    with ThreadPoolExecutor(len(INDICADORES)) as grupo:
        return [x for x in grupo.map(uno, INDICADORES) if x]
