import os
import math
import json
import geopandas as gpd
from shapely.geometry import Point, mapping

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHP_PATH = os.path.join(BASE_DIR, "data", "manzanas_vina.shp")

manzanas = gpd.read_file(SHP_PATH).to_crs(epsg=4326)

def _clean(v):
    try:
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
    except Exception:
        pass
    try:
        if hasattr(v, "item"):
            return v.item()
    except Exception:
        pass
    return v

def buscar_manzana(lat, lon):
    p = Point(lon, lat)
    area = p.buffer(0.00005)  # ~3–5m aprox

    try:
        idx = list(manzanas.sindex.intersection(area.bounds))
        candidatos = manzanas.iloc[idx]
    except Exception:
        candidatos = manzanas

    hits = candidatos[candidatos.intersects(area)]
    if hits.empty:
        return None

    hit = hits.iloc[0]

    # props (sin geometry)
    props = hit.drop(labels=["geometry"]).to_dict()
    props = {k: _clean(v) for k, v in props.items()}

    # geometry a GeoJSON (dict)
    geom_geojson = mapping(hit.geometry)

    # bbox
    minx, miny, maxx, maxy = hit.geometry.bounds

    # manzana completa tipo Feature
    feature = {
        "type": "Feature",
        "properties": props,
        "geometry": geom_geojson
    }

    return {
        "props": props,
        "feature": feature,  # 👈 polígono listo para guardar/mostrar
        "bbox": [minx, miny, maxx, maxy]
    }
