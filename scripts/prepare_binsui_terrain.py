"""Prepare offline terrain grids and dated photography for the Binsui 3D viewer."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import tempfile
import subprocess

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/terrain"
PREPARED = ROOT / "data/processed/terrain_3d"
FULL = (126.30, 44.15, 131.35, 45.95)
PILOT = (128.57, 44.78, 129.08, 44.98)

def download(spec):
    resolution, lat, lon = spec
    code = 30 if resolution==90 else 10
    stem=f"Copernicus_DSM_COG_{code}_N{lat:02d}_00_E{lon:03d}_00_DEM"
    path=RAW/(stem+".tif")
    url=f"https://copernicus-dem-{resolution}m.s3.amazonaws.com/{stem}/{stem}.tif"
    if not path.is_file():
        with tempfile.TemporaryDirectory(dir=RAW) as tmp:
            cache=Path(tmp)/"dem.tif"
            subprocess.run(["curl","--fail","--location","--silent","--show-error","--retry","3",
                            "--retry-all-errors","--connect-timeout","9","--max-time","120",
                            "-o",str(cache),url],check=True)
            with rasterio.open(cache) as src:
                if src.crs.to_epsg()!=4326 or not src.bounds.left<=lon+.5<src.bounds.right:
                    raise ValueError("Unexpected DEM tile")
            cache.replace(path)
    return path,dict(name=path.name,source=url,native_m=resolution,sha256=hashlib.sha256(path.read_bytes()).hexdigest())

def elevation(name,bounds,paths,spacing):
    # Align sample centres with both edges of the displayed Web Mercator rectangle.
    w,s,e,n=transform_bounds("EPSG:4326","EPSG:3857",*bounds)
    at=math.cos(math.radians((bounds[1]+bounds[3])/2))
    nx=math.ceil((e-w)*at/spacing)+1; ny=math.ceil((n-s)*at/spacing)+1
    dx=(e-w)/(nx-1); dy=(n-s)/(ny-1)
    grid=from_bounds(w-dx/2,s-dy/2,e+dx/2,n+dy/2,nx,ny)
    z=np.full((ny,nx),-9999,dtype="float32")
    for path in paths:
        with rasterio.open(path) as src, WarpedVRT(src,crs="EPSG:3857",transform=grid,width=nx,height=ny,
                  nodata=-9999,src_nodata=src.nodata,resampling=Resampling.bilinear) as target:
            arr=target.read(1)
            valid=(arr!=-9999)&np.isfinite(arr)
            z[valid]=arr[valid]
    if not np.isfinite(z).all() or not (-50<z.min()<z.max()<2400):
        raise ValueError(f"Incomplete {name} terrain: {z.min()} .. {z.max()}")
    # Encode raw integer metres in RGB to allow offline decoding with a browser canvas.
    encoded=np.rint(z+100).astype("uint16")
    rgb=np.stack([(encoded>>8).astype("uint8"),(encoded&255).astype("uint8"),np.zeros(z.shape,"uint8")],axis=-1)
    img=PREPARED/(name+".png")
    Image.fromarray(rgb).save(img,compress_level=8)
    return dict(file=img.name,bounds=bounds,nx=nx,ny=ny,spacing_m=spacing,min_m=round(float(z.min())),max_m=round(float(z.max())),
                sha256=hashlib.sha256(img.read_bytes()).hexdigest())

def mercator_image(src,bounds,dest):
    # Both legacy Sentinel mosaics are regular longitude/latitude, north up. Resample latitude
    # on Mercator rows to match the terrain and the online XYZ tile rows.
    with Image.open(src) as source:
        im=source.convert("RGB")
    _,south,_,north=bounds
    merc=lambda x:math.asinh(math.tan(math.radians(x)))
    yy=np.linspace(merc(north),merc(south),im.height+1)
    lat=np.degrees(np.arctan(np.sinh((yy[:-1]+yy[1:])/2)))
    rows=(north-lat)/(north-south)*im.height-.5
    lo=np.floor(rows).astype(int);frac=(rows-lo)[:,None,None]
    arr=np.array(im)
    sampled=(1-frac)*arr[lo.clip(0,im.height-1)]+frac*arr[(lo+1).clip(0,im.height-1)]
    Image.fromarray(np.rint(sampled).astype("uint8")).save(dest,quality=94,subsampling=0)
    return dict(file=dest.name,bounds=bounds,width=im.width,height=im.height)

def main():
    PREPARED.mkdir(parents=True,exist_ok=True)
    specs=[(90,lat,lon) for lat in (44,45) for lon in range(126,132)]+[(30,44,lon) for lon in (128,129)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        files=list(pool.map(download,specs))
    print("DEM tiles",len(files),flush=True)
    grids=[elevation("full_dem",FULL,[p for p,s in files if s["native_m"]==90],120),
           elevation("pilot_dem",PILOT,[p for p,s in files if s["native_m"]==30],30)]
    photos=[mercator_image(ROOT/"data/raw/binsui_basemaps/satellite.jpg",FULL,PREPARED/"full_2020.jpg"),
            mercator_image(RAW/"s2cloudless-2020_yabuli.jpg",PILOT,PREPARED/"pilot_2020.jpg")]
    source=ROOT/"outputs/yabuli_zhishan/1985影像寻线/05-14配准真彩.tif"
    with rasterio.open(source) as ds:
        if ds.crs.to_epsg()!=3857: raise ValueError("Historical imagery CRS")
        historical=Image.fromarray(ds.read([1,2,3]).transpose(1,2,0))
        historical.save(PREPARED/"pilot_1985.jpg",quality=93,subsampling=0)
        photos.append(dict(file="pilot_1985.jpg",bounds=transform_bounds(ds.crs,"EPSG:4326",*ds.bounds),
                           width=ds.width,height=ds.height,source=str(source.relative_to(ROOT))))
    manifest=dict(terrain=grids,photos=photos,tiles=[s for p,s in files])
    (PREPARED/"sources.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
    print([(g["nx"],g["ny"],g["min_m"],g["max_m"]) for g in grids],flush=True)

if __name__=="__main__": main()
