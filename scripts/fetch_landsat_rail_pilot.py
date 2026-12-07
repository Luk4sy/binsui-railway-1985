"""Cache native 30 m Landsat TM bands for the pilot and its western/eastern training areas."""
import argparse
import hashlib
import json
import math
import tempfile
import threading
import time
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import rasterio
import requests
from rasterio.transform import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/raw/landsat"
ITEM = "LT05_L2SP_116029_19850514_02_T2"
CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/"
BANDS = ("blue", "green", "red", "nir08", "swir16", "swir22", "qa_pixel", "qa_radsat")
EXTENT = (128.34, 44.70, 129.13, 45.00)


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def get_json(url, **kwargs):
    response = requests.get(url, timeout=30, **kwargs)
    response.raise_for_status()
    return response.json()


_SAS_LOCK = threading.Lock()
_SAS = {}

def access_query(href):
    """Use one short-lived SAS per storage container without storing it on disk."""
    parts = urlsplit(href)
    key = (parts.hostname.split(".")[0], parts.path.strip("/").split("/")[0])
    with _SAS_LOCK:
        token, expiry = _SAS.get(key, (None, 0))
        if time.monotonic() < expiry:
            return token
        service = "https://planetarycomputer.microsoft.com/api/sas/v1/token/" + "/".join(key)
        for attempt in range(5):
            response = requests.get(service, timeout=35)
            if response.status_code != 429:
                response.raise_for_status()
                token = response.json()["token"].lstrip("?")
                _SAS[key] = (token, time.monotonic()+1000)
                return token
            match = re.search(r"(\d+) seconds", response.text)
            delay = int(response.headers.get("Retry-After") or (match[1] if match else "60"))
            time.sleep(min(65, max(3, delay+2)))
        raise RuntimeError("Landsat public signing endpoint is rate limited")

def scene_path(item):
    return FOLDER / ("亚布力_" + item.split("_")[3] + "_TM原始波段.tif")


def fetch(item_id, *, extent=EXTENT, stack=None, item=None, quiet=False):
    stack = scene_path(item_id) if stack is None else Path(stack)
    stack.parent.mkdir(parents=True, exist_ok=True)
    source = stack.with_suffix(".source.json")
    if stack.exists() and source.exists():
        saved = json.loads(source.read_text())
        if saved["item"] == item_id and list(extent) == saved["west_south_east_north"] and digest(stack) == saved["sha256"]:
            return stack
    item = item or get_json(CATALOG + item_id)
    props = item["properties"]
    aff = Affine(*props["proj:transform"][:6])
    crs = rasterio.crs.CRS.from_epsg(props["proj:epsg"])
    bounds = transform_bounds("EPSG:4326", crs, *extent, densify_pts=21)
    grid = from_bounds(*bounds, transform=aff)
    left, top = math.floor(grid.col_off), math.floor(grid.row_off)
    window = Window(left, top, math.ceil(grid.col_off + grid.width) - left, math.ceil(grid.row_off + grid.height) - top)
    href = item["assets"]["red"]["href"]
    sig = access_query(href)

    def read_band(name):
        url = item["assets"][name]["href"] + "?" + sig
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="35",
                              GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1", CPL_VSIL_CURL_USE_HEAD="NO"):
                with rasterio.open(url) as ds:
                    if ds.crs != crs or ds.transform != aff or ds.dtypes[0] != "uint16":
                        raise ValueError("Unexpected source grid or sample type")
                    # Adjacent Landsat paths can cover only one end of the study area.
                    # Keep the same grid. Outside-scene reflectance stays fill and is masked in analysis.
                    values = ds.read(1, window=window, boundless=True, fill_value=0)
                    if values.shape != (window.height, window.width):
                        raise ValueError("Scene does not cover the crop")
            return values
        except Exception as error:
            raise RuntimeError(f"Could not read Landsat asset {name} ({type(error).__name__})") from None

    metadata_url = item["assets"]["mtl.json"]["href"]
    product = get_json(metadata_url + "?" + sig)["LANDSAT_METADATA_FILE"]
    l1 = product.get("LEVEL1_PROCESSING_RECORD", {})
    profile = dict(driver="GTiff", width=window.width, height=window.height, count=len(BANDS), dtype="uint16",
                   crs=crs, transform=rasterio.windows.transform(window, aff), compress="deflate", predictor=2,
                   tiled=True, blockxsize=256, blockysize=256)
    with tempfile.TemporaryDirectory(dir=stack.parent) as tmp:
        tif, manifest = Path(tmp) / "stack.tif", Path(tmp) / "source.json"
        with ThreadPoolExecutor(max_workers=3) as pool, rasterio.open(tif, "w", **profile) as dst:
            for i, (band, data) in enumerate(zip(BANDS, pool.map(read_band, BANDS), strict=True), 1):
                dst.write(data, i)
                dst.set_band_description(i, band)
                if not quiet:
                    print(band, data.shape, int(np.max(data)), flush=True)
            dst.update_tags(landsat_item=item_id, acquired=props["datetime"])
        info = dict(item=item_id, stac=CATALOG + item_id, acquired=props["datetime"], tier=props["landsat:collection_category"],
                    epsg=props["proj:epsg"], gsd_m=props["gsd"], west_south_east_north=extent,
                    window=[left, top, window.width, window.height], bands=list(BANDS),
                    urls={b: item["assets"][b]["href"] for b in BANDS}, metadata_url=metadata_url,
                    l1_processing=l1.get("PROCESSING_LEVEL"), geometric_rmse_m=l1.get("GEOMETRIC_RMSE_MODEL"),
                    reflectance_mult=float(product["LEVEL2_SURFACE_REFLECTANCE_PARAMETERS"]["REFLECTANCE_MULT_BAND_3"]),
                    reflectance_add=float(product["LEVEL2_SURFACE_REFLECTANCE_PARAMETERS"]["REFLECTANCE_ADD_BAND_3"]),
                    sha256=digest(tif))
        manifest.write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n")
        tif.replace(stack)
        manifest.replace(source)
    if not quiet:
        print(stack)
    return stack


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("item", nargs="?", default=ITEM)
    fetch(args.parse_args().item)
