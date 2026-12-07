"""Publish the 1985–present Binsui terrain viewer at the full-line and pilot entry points."""
import base64
import json
import io
import math
import subprocess

import numpy as np
from PIL import Image
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import LineString, Point

from infer_1985 import active_binsui

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT/"outputs"
PREPARED = ROOT/"data/processed/terrain_3d"
OUT = OUTPUTS/"yabuli_zhishan"
PILOT = OUT
PORTALS = {181492133, 554597913}

# The 2D pilot and the Landsat comparison use this geographic grid and GeoPackage.
WEST, EAST, SOUTH, NORTH = 128.57, 129.08, 44.78, 44.98
KM_LON = 111.32 * math.cos(math.radians((SOUTH + NORTH) / 2))
KM_LAT = 111.13
LONS = np.linspace(WEST, EAST, 365)
LATS = np.linspace(SOUTH, NORTH, 195)

def terrain():
    z = np.full((len(LATS), len(LONS)), np.nan)
    for degree in (128,129):
        filename=f"Copernicus_DSM_COG_30_N44_00_E{degree}_00_DEM.tif"
        with Image.open(ROOT/"data/raw/terrain"/filename) as tile:
            dx,dy,_=tile.tag_v2[33550]
            _,_,_,west,north,_=tile.tag_v2[33922]
            cols=(LONS>=degree) & (LONS<degree+1)
            ix=np.rint((LONS[cols]-west)/dx).astype(int)
            iy=np.rint((north-LATS)/dy).astype(int)
            z[:,cols]=np.asarray(tile)[np.ix_(iy,ix)]
    if not np.isfinite(z).all() or not 0<z.min()<z.max()<2500:
        raise ValueError("Invalid or incomplete elevation coverage")
    return z.round().astype(int)

def features(layer):
    cmd="import geopandas as g,sys;print(g.read_file(sys.argv[1],layer=sys.argv[2]).to_json())"
    return json.loads(subprocess.check_output([ROOT/".venv/bin/python","-c",cmd,OUT/"pilot.gpkg",layer]))["features"]

def read(file):
    return json.loads(file.read_text())

def image_data(path):
    mime="png" if path.suffix==".png" else "jpeg"
    return "data:image/"+mime+";base64,"+base64.b64encode(path.read_bytes()).decode("ascii")

def bend_location():
    features=read(PILOT/"1985影像寻线/寻线线索.geojson")["features"]
    segment=next(f for f in features if f["properties"].get("id")=="M26" and
                 f["properties"].get("role")=="image_path" and f["properties"].get("date")=="05-14")
    utm=Transformer.from_crs(4326,32652,always_xy=True)
    ll=Transformer.from_crs(32652,4326,always_xy=True)
    projected=LineString([utm.transform(lon,lat) for lon,lat in segment["geometry"]["coordinates"]])
    straight=LineString([projected.coords[0],projected.coords[-1]])
    point=max((Point(p) for p in projected.coords),key=straight.distance)
    return list(ll.transform(point.x,point.y))

def map_data():
    refs=read(OUTPUTS/"1985滨绥线综合重建.geojson")["features"]
    sections=[]
    for f in refs:
        q=f["properties"]
        sections.append(dict(id=q["start"],end=q["end"],name=q["names"],route=q["route"],km=q["historical_km"],
                  tier=q["tier"],label=q["tier_label"],note=q.get("image_note") or q.get("image_review") or q["reason"],
                  source=q["source"],proof=q.get("evidence_file"), coords=f["geometry"]["coordinates"] if f["geometry"] else []))
    if len({s["id"] for s in sections})!=len(sections) or any((s["tier"]=="unresolved") == bool(s["coords"]) for s in sections):
        raise ValueError("Invalid interval geometry or duplicated station-table identifier")
    src=OUTPUTS/"full_line_matching"
    records=read(src/"inputs.json")["stations"]
    reviews=read(src/"核查摘要.json")["reviews"]
    sites=[]
    for s in records:
        rev=reviews[s["id"]]
        selected=rev["chosen"] or rev["priority"]
        pos=next((c for c in s["candidates"] if c["id"]==selected and c["kind"] in ("station","former_station")),None)
        sites.append(dict(id=s["id"],name=s["name"],km=s["km"],status=rev["label"],alias=s["alias"],
                          coords=[pos["lon"],pos["lat"]] if pos else None))
    raw=read(ROOT/"data/raw/station_matching/full_line/track_ways.json")["elements"]
    def coords(w):
        return [[p["lon"],p["lat"]] for p in w["geometry"]]
    modern=[coords(w) for w in raw if active_binsui(w["tags"])]
    tunnels=[coords(w) for w in raw if w["id"] in PORTALS]
    if len(tunnels)!=len(PORTALS):
        raise ValueError("Tunnel references missing")
    manifest=read(PREPARED/"sources.json")
    grids=[{k:v for k,v in r.items() if k!="sha256"}|dict(uri=image_data(PREPARED/r["file"])) for r in manifest["terrain"]]
    photos=[dict(bounds=r["bounds"],uri=image_data(PREPARED/r["file"])) for r in manifest["photos"]]
    return dict(sections=sections,sites=sites,modern=modern,tunnels=tunnels,bend=bend_location(),grids=grids,photos=photos,
                samples=read(ROOT/"data/raw/terrain/world_imagery_samples.json"))

def build():
    data=map_data()
    source_dir=Path(__file__).resolve().parent
    vendor=ROOT/"data/raw/terrain/vendor"
    template=(source_dir/"terrain_preview.html").read_text()
    for token,value in (("/* THREE */",(vendor/"three.min.js").read_text()),("/* ORBIT */",(vendor/"OrbitControls.js").read_text()),
                        ("/* VIEWER */",(source_dir/"terrain_viewer.js").read_text()),
                        ("/* SCENE */",json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False))):
        template=template.replace(token,value)
    for name,default,root in [(OUTPUTS/"滨绥铁路三维重建.html","full",""),(PILOT/"terrain_3d.html","pilot","../")]:
        preview="滨绥铁路三维全线预览.png" if default=="full" else "卫星地形预览.png"
        preview_path=name.parent/preview
        if preview_path.is_file():
            with Image.open(preview_path) as image:
                image.thumbnail((1280,760))
                encoded=io.BytesIO()
                image.convert("RGB").save(encoded,"JPEG",quality=86)
            preview="data:image/jpeg;base64,"+base64.b64encode(encoded.getvalue()).decode("ascii")
        name.write_text(template.replace("__START__",default).replace("__OUT__",root).replace("__PREVIEW__",preview))
    print("Terrain viewer:",sum(bool(s["coords"]) for s in data["sections"]),"mapped /",len(data["sections"]),"intervals")

if __name__=="__main__":
    build()
