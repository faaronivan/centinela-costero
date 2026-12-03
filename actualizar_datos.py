import os
import json
from datetime import datetime, timedelta, timezone
import requests
import ee


def inicializar_gee():
    key_json = os.environ.get("GEE_SERVICE_ACCOUNT_KEY")
    if not key_json:
        raise RuntimeError("Falta la variable de entorno GEE_SERVICE_ACCOUNT_KEY")

    info = json.loads(key_json)
    credentials = ee.ServiceAccountCredentials(
        email=info["client_email"],
        key_data=key_json
    )
    ee.Initialize(credentials=credentials, project=info.get("project_id"))


def main():
    inicializar_gee()

    # Zona de estudio definida en Chuburná Puerto, Yucatán
    bounds = [-89.90, 21.22, -89.75, 21.34]  # oeste, sur, este, norte
    region = ee.Geometry.Rectangle(bounds)

    punto_marino = ee.Geometry.Point([-89.82, 21.28])
    zona_medicion = punto_marino.buffer(1500)

    hoy = datetime.now(timezone.utc)
    inicio = hoy - timedelta(days=45)

    coleccion = (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterBounds(region)
        .filterDate(inicio.strftime("%Y-%m-%d"), hoy.strftime("%Y-%m-%d"))
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 35))
        .sort("system:time_start", False)
    )

    cantidad = coleccion.size().getInfo()
    if cantidad == 0:
        coleccion = (
            ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
            .filterBounds(region)
            .filterDate(inicio.strftime("%Y-%m-%d"), hoy.strftime("%Y-%m-%d"))
            .sort("system:time_start", False)
        )

    imagen = ee.Image(coleccion.first())

    # Fecha real de captura del satélite
    timestamp_ms = imagen.get("system:time_start").getInfo()
    fecha_satelite = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    nubosidad = imagen.get("CLOUDY_PIXEL_PERCENTAGE").getInfo()

    # Cálculo de NDCI (B5 - B4) / (B5 + B4) y NDTI (B4 - B3) / (B4 + B3)
    ndci = imagen.normalizedDifference(["B5", "B4"]).rename("NDCI")
    ndti = imagen.normalizedDifference(["B4", "B3"]).rename("NDTI")

    metricas = ndci.addBands(ndti).reduceRegion(
        reducer=ee.Reducer.mean(),
        geometry=zona_medicion,
        scale=10,
        maxPixels=1e8
    ).getInfo()

    val_ndci = metricas.get("NDCI")
    val_ndti = metricas.get("NDTI")

    # Estimación empírica de Clorofila-a (mg/m³) a partir de NDCI para alerta temprana
    if val_ndci is not None:
        chla_estimada = max(0.2, 14.039 + 86.115 * val_ndci + 194.325 * (val_ndci ** 2))
        if val_ndci < 0:
            chla_estimada = max(0.2, 2.5 + (val_ndci * 5.0))
    else:
        chla_estimada = None

    # Descargar imagen satelital real RGB recortada estrictamente a Chuburná
    url_png = imagen.getThumbURL({
        "bands": ["B4", "B3", "B2"],
        "min": 100,
        "max": 2200,
        "gamma": 1.35,
        "region": region,
        "dimensions": 1024,
        "format": "png"
    })

    resp = requests.get(url_png, timeout=120)
    resp.raise_for_status()
    with open("sentinel_chuburna.png", "wb") as f:
        f.write(resp.content)

    # Hora local México (UTC-6)
    hora_mx = hoy - timedelta(hours=6)

    datos = {
        "satelite": "Sentinel-2 (COPERNICUS/S2_SR_HARMONIZED)",
        "fecha_satelite": fecha_satelite,
        "fecha_ejecucion": hora_mx.strftime("%Y-%m-%d %H:%M (Hora México)"),
        "nubosidad_porcentaje": round(float(nubosidad), 1) if nubosidad is not None else None,
        "coordenadas": {
            "centro_leaflet": [21.28, -89.82],
            "bounds_leaflet": [[21.22, -89.90], [21.34, -89.75]],
            "punto_medicion": [-89.82, 21.28],
            "buffer_metros": 1500
        },
        "metricas": {
            "ndci": round(float(val_ndci), 4) if val_ndci is not None else None,
            "ndti": round(float(val_ndti), 4) if val_ndti is not None else None,
            "clorofila_estimada": round(float(chla_estimada), 2) if chla_estimada is not None else None
        }
    }

    with open("datos.json", "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)

    print("Actualización completada:", datos)


if __name__ == "__main__":
    main()