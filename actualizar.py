"""Pone al día noticias.json: titulares y datos públicos. Lo ejecuta GitHub; no usa claves ni datos de nadie.

Si una fuente falla, se conserva lo último que se leyó de ella.
"""

import datetime as dt
import json
from pathlib import Path

from integraciones.banxico import INDICADORES, leer_indicadores
from integraciones.noticias import CANALES, DIAS, leer_canales, menciones

ARCHIVO = Path(__file__).with_name("noticias.json")
POR_FUENTE = 12


def main() -> None:
    antes = json.loads(ARCHIVO.read_text("utf-8"))
    ahora = dt.datetime.now(dt.UTC).replace(tzinfo=None, microsecond=0)
    marca = ahora.isoformat() + "Z"
    exitos = {f["nombre"]: f["exito"] for f in antes["fuentes"]}
    notas = {n["enlace"]: n for n in antes["notas"]}
    fuentes = []
    for canal, leidas, completo in leer_canales(ahora):
        for n in leidas:
            if n.tipo != "programa" and n.enlace.startswith("https://"):
                notas[n.enlace] = {
                    "fuente": n.fuente, "nivel": n.nivel, "tipo": n.tipo, "titulo": n.titulo, "resumen": "",
                    "enlace": n.enlace, "audio": n.audio, "publicada": n.publicada.isoformat() + "Z",
                    "menciona": menciones(f"{n.titulo} {n.resumen}")}
        fuentes.append({"nombre": canal.nombre, "nivel": canal.nivel, "fallo": not completo,
                        "exito": marca if completo else exitos.get(canal.nombre)})
        print(canal.nombre, len(leidas), "bien" if completo else "FALLÓ")
    if all(f["fallo"] for f in fuentes):
        raise SystemExit("No respondió ninguna fuente: no se cambia nada.")

    limite, cuenta, quedan = (ahora - dt.timedelta(days=DIAS)).isoformat(), {}, []
    for n in sorted(notas.values(), key=lambda x: x["publicada"], reverse=True):
        cuenta[n["fuente"]] = cuenta.get(n["fuente"], 0) + 1
        if cuenta[n["fuente"]] <= POR_FUENTE and n["publicada"] >= limite:
            quedan.append(n | {"id": len(quedan) + 1})

    valores = {i["clave"]: i for i in antes["indicadores"]}
    for x in leer_indicadores():
        _, nombre, unidad, _, termino = INDICADORES[x.clave]
        valores[x.clave] = {"clave": x.clave, "nombre": nombre, "unidad": unidad, "termino": termino,
                            "valor": float(x.valor), "fecha": x.fecha.isoformat()}
    print("Indicadores", len(valores), "Notas", len(quedan))
    nuevo = {"indicadores": [valores[c] for c in INDICADORES if c in valores], "fuentes": fuentes,
             "agenda": antes["agenda"], "notas": quedan}
    ARCHIVO.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1) + "\n", "utf-8")


if __name__ == "__main__":
    main()
