"""Select locally clear 1985 Landsat 5 TM scenes and cache native multispectral corridor windows."""
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import numpy as np
import rasterio
import requests
from rasterio.transform import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from shapely.geometry import box, shape
from fetch_landsat_rail_pilot import ROOT, fetch, get_json, access_query

proj = Path.home() / "Applications/anaconda3/envs/ugod5300/share/proj"
if proj.exists():
    os.environ.setdefault("PROJ_DATA", str(proj))
RAW = ROOT / "data/raw/landsat/full_line"
OUT = ROOT / "outputs/全线1985影像核查"
# Each chip includes the target and nearby railway controls. Bounds in WGS84.
BLOCKS = {
    "哈尔滨": (126.565,45.663,126.852,45.799),
    "玉泉": (127.043,45.287,127.425,45.507),
    "平山": (127.365,45.218,127.763,45.350),
    "乌吉密": (127.607,45.169,127.985,45.302),
    "高岭子": (128.587,44.761,129.019,44.977),
    "海林": (129.032,44.493,129.517,44.667),
    "牡丹江": (129.458,44.504,129.953,44.643),
    "穆棱": (129.832,44.475,130.572,44.721),
    "绥芬河": (130.572,44.357,131.171,44.631),
}
QUALITY_BOUNDS = {
    "玉泉": (127.133,45.306,127.343,45.440),
    "高岭子": (128.822,44.817,129.006,44.967),
    "海林": (129.182,44.499,129.410,44.596),
    "绥芬河": (130.791,44.365,131.159,44.474),
}
SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
def catalogue():
    existing = ROOT / "tmp/full_line_1985_catalog.json"
    if existing.exists():
        return json.loads(existing.read_text())
    url = SEARCH
    params = dict(collections="landsat-c2-l2", bbox="126.51,44.34,131.2,45.81",
                  datetime="1985-01-01/1985-12-31", limit=100)
    items = []
    while url:
        result = get_json(url, params=params)
        items.extend(result["features"])
        url = next((l["href"] for l in result["links"] if l["rel"] == "next"), None)
        params = None
    existing.parent.mkdir(exist_ok=True)
    existing.write_text(json.dumps(items))
    return items

def local_quality(item, bounds):
    href = item["assets"]["qa_pixel"]["href"]
    signed = href + "?" + access_query(href)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="25",
                      GDAL_HTTP_MAX_RETRY="1", CPL_VSIL_CURL_USE_HEAD="NO"):
        with rasterio.open(signed) as ds:
            w = from_bounds(*transform_bounds("EPSG:4326", ds.crs, *bounds), transform=ds.transform)
            qa = ds.read(1, window=w, out_shape=(96,128), boundless=True, fill_value=1)
    return round(float(np.mean(((qa & 59) == 0) & (qa != 0))), 4)

def select(block, bounds, items):
    cache = RAW / block / "质量筛选.json"
    old = json.loads(cache.read_text()) if cache.exists() else {}
    if old.get("qa_version")==3:
        return old
    qa_bounds = QUALITY_BOUNDS.get(block,bounds)
    rect = box(*qa_bounds)
    choices = []
    for item in items:
        props = item["properties"]
        if not item["id"].startswith("LT05_L2SP") or props["landsat:collection_category"] != "T1":
            continue
        cover = shape(item["geometry"]).intersection(rect).area / rect.area
        if cover >= .89:
            month = int(item["id"].split("_")[3][4:6])
            winter = month not in range(4, 12)
            choices.append((winter, props["eo:cloud_cover"], item["id"], item))
    # Rank by local QA, not the detectability of the line. Include winter only as a fallback.
    rows = list(old.get("checked",[])) if tuple(old.get("quality_bbox",old.get("bbox",[]))) == qa_bounds else []
    for _, cc, item_id, item in sorted(choices):
        if any(r["item"]==item_id for r in rows):
            continue
        # Extend the search through all seasons when the first nine left a cloudy third date.
        if len(rows)>=9 and len({r["item"].split("_")[3] for r in rows if r["local_clear"]>=.92})>=3:
            break
        for attempt in range(2):
            try:
                quality = local_quality(item, qa_bounds)
                rows.append(dict(item=item_id, local_clear=quality, scene_cloud=cc))
                break
            except Exception as error:
                if attempt:
                    print("QA skipped", block, item_id, type(error).__name__, flush=True)
    rows.sort(key=lambda x:(-x["local_clear"], x["scene_cloud"], x["item"]))
    dates = set()
    selected = []
    for r in rows:
        date = r["item"].split("_")[3]
        if date not in dates:
            selected.append(r["item"])
            dates.add(date)
        if len(selected) == 3:
            break
    if len(selected) != 3:
        raise ValueError(f"{block} has only {len(selected)} distinct acquisitions")
    result=dict(qa_version=3,block=block,bbox=list(bounds),quality_bbox=list(qa_bounds),checked=rows,selected=selected)
    cache.parent.mkdir(parents=True,exist_ok=True)
    cache.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    return result

def get_block(block, items):
    bounds = BLOCKS[block]
    sel = select(block, bounds, items)
    lookup = {i["id"]:i for i in items}
    print(block, [(r["item"], r["local_clear"]) for r in sel["checked"] if r["item"] in sel["selected"]],flush=True)
    for item_id in sel["selected"]:
        for attempt in range(3):
            try:
                fetch(item_id, extent=bounds, stack=RAW/block/(item_id+".tif"),item=lookup[item_id],quiet=True)
                break
            except Exception as e:
                if attempt==2:
                    raise RuntimeError(f"{block} {item_id} {type(e).__name__}") from None
    print("ready", block, flush=True)

if __name__=="__main__":
    items=catalogue()
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs=[pool.submit(get_block,b,items) for b in BLOCKS]
        for job in as_completed(jobs):
            job.result()
