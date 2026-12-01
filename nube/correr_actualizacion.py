"""Actualizacion en la nube (GitHub Actions, cada 10 minutos).

1. Baja del almacen privado lo que el programa necesita (capas, datos anteriores, contactos, estado de alertas).
2. Corre visualizador/actualizar.py: estaciones CBDMQ y EPMAPS, rios, pronostico y alertas de Telegram.
3. Sube al almacen los datos nuevos (los lee la pagina web) y el estado de las alertas.
"""
import datetime as dt
import json
import os
import sys

import kv

NUBE = os.path.dirname(os.path.abspath(__file__))
DATOS = os.path.join(NUBE, "visualizador", "datos")
ALERTAS = os.path.join(NUBE, "alertas")
BOLETINES = os.path.join(NUBE, "pronostico", "boletines")


def preparar():
    if not kv.bajar_a_archivo("capas", os.path.join(DATOS, "capas.js")):
        sys.exit("Falta subir las capas al almacen (herramientas/subir_datos.py)")
    kv.bajar_a_archivo("tiempo_real", os.path.join(DATOS, "tiempo_real.js"))
    kv.bajar_a_archivo("geo_pronostico", os.path.join(NUBE, "pronostico", "geo_pronostico.json"))
    kv.bajar_a_archivo("estado_alertas", os.path.join(ALERTAS, "estado_alertas.json"))
    cuadros = kv.leer_bytes("goes_cuadros")  # imagenes del satelite de la ultima hora (para la animacion)
    if cuadros:
        open(os.path.join(DATOS, "goes_cuadros.npz"), "wb").write(cuadros)
    if not kv.bajar_a_archivo("destinos", os.path.join(ALERTAS, "alertas_contactos.json")):
        json.dump({"destinos": []}, open(os.path.join(ALERTAS, "alertas_contactos.json"), "w", encoding="utf8"))
    # estado del boletin de hoy (lo deja correr_pronostico.py): se marca con un archivo vacio con su hora
    b = kv.leer("boletin_hoy")
    if b:
        b = json.loads(b)
        os.makedirs(BOLETINES, exist_ok=True)
        ruta = os.path.join(BOLETINES, b["archivo"])
        open(ruta, "w").close()
        os.utime(ruta, (b["ts"], b["ts"]))


def dia_anterior_estaciones(actualizar):
    """Datos hora por hora del dia anterior en cada estacion (pestaña Historico). Una sola vez al dia, despues de la 1h00."""
    ahora = dt.datetime.now()
    ayer = (ahora - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    texto = kv.leer("estaciones_dias")
    previo = json.loads(texto.split("=", 1)[1].rstrip(";\n")) if texto else {}
    if ahora.hour < 1:
        return
    import dias_estaciones
    capas = json.loads(open(os.path.join(DATOS, "capas.js"), encoding="utf8").read().split("=", 1)[1].rstrip(";\n"))
    if ayer not in previo.get("dias", {}):
        previo = actualizar.con_limite(lambda: dias_estaciones.agregar(previo, capas, ayer), 240)
        kv.guardar("estaciones_dias", dias_estaciones.texto(previo))
        print("Dia anterior de las estaciones guardado:", ayer, len(previo["dias"][ayer]["estaciones"]), "estaciones")
    # archivo mensual: CBDMQ tal como llega (cada 5 minutos) y EPMAPS hora por hora, con su Excel para descargar
    import archivo_mensual
    alm = archivo_mensual.Almacen(kv)
    if not archivo_mensual.archivado(alm, ayer):
        m = actualizar.con_limite(lambda: archivo_mensual.agregar_dia(alm, ayer, previo["dias"][ayer]), 300)
        print("Archivo mensual al dia:", ayer, m)
        return
    # repaso: si una estacion se quedo sin transmision (por ejemplo, chip o plan de datos vencido), al volver envia lo que guardo y
    # esos registros llegan a LI-COR dias despues. Una vez al dia, desde las 12h00, se vuelven a pedir los 7 dias anteriores a ayer
    hoy = ahora.strftime("%Y-%m-%d")
    if ahora.hour >= 12 and kv.leer("archivo_repaso") != hoy:

        def repasar():
            dias = [(ahora - dt.timedelta(days=k)).strftime("%Y-%m-%d") for k in range(8, 1, -1)]
            for mes in sorted({d[:7] for d in dias}):
                c = None
                for d in (d for d in dias if d.startswith(mes)):
                    c = archivo_mensual.unir(alm, f"archivo_cbdmq_{mes}", archivo_mensual.cbdmq_crudo(d))
                if c is not None:
                    alm.guardar(f"excel_cbdmq_{mes}", archivo_mensual.excel(c, archivo_mensual.LEAME_CBDMQ, True), archivo_mensual.XLSX)
            return dias
        try:
            dias = actualizar.con_limite(repasar, 400)
            kv.guardar("archivo_repaso", hoy)
            print("Repaso del archivo (registros que llegaron tarde):", dias[0], "a", dias[-1])
        except Exception as e:
            print("Repaso del archivo sin completar:", str(e)[:150])


def main():
    preparar()
    sys.path.insert(0, os.path.join(NUBE, "visualizador"))
    import actualizar
    actualizar.main()
    kv.subir_archivo("tiempo_real", os.path.join(DATOS, "tiempo_real.js"))
    if os.path.exists(os.path.join(DATOS, "goes_cuadros.npz")):
        kv.guardar_bytes("goes_cuadros", open(os.path.join(DATOS, "goes_cuadros.npz"), "rb").read())
    # registro de alertas enviadas por Telegram (lo usa el informe semanal)
    try:
        tr = json.loads(open(os.path.join(DATOS, "tiempo_real.js"), encoding="utf8").read().split("=", 1)[1].rstrip(";\n"))
        nuevos = (tr.get("alertas") or {}).get("items_enviados") or []
        if nuevos:
            hist = json.loads(kv.leer("historial_alertas") or "[]") + nuevos
            limite = (dt.datetime.now() - dt.timedelta(days=60)).strftime("%Y-%m-%d")
            kv.guardar("historial_alertas", json.dumps([h for h in hist if h["hora"] >= limite], ensure_ascii=False))
    except Exception as e:
        print("No se pudo guardar el registro de alertas:", str(e)[:100])
    try:
        dia_anterior_estaciones(actualizar)
    except Exception as e:
        print("No se pudo guardar el dia anterior de las estaciones:", str(e)[:150])
    estado = os.path.join(ALERTAS, "estado_alertas.json")
    if os.path.exists(estado):
        kv.subir_archivo("estado_alertas", estado)
    print("Datos subidos al almacen", dt.datetime.now().strftime("%Y-%m-%d %H:%M"))


if __name__ == "__main__":
    main()
