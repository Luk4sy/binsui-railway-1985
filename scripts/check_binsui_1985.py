"""Blind three-date Landsat check of every remaining historical station interval."""
import csv
import json
import math
from collections import defaultdict
from itertools import combinations, permutations, product
from pathlib import Path

import numpy as np
import pyogrio
import rasterio
import shapely
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.warp import Resampling, transform_bounds
from scipy import ndimage as nd
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import substring, transform, unary_union
from sklearn.ensemble import RandomForestClassifier
from skimage.feature import match_template

from fetch_binsui_1985 import BLOCKS, OUT, RAW, ROOT
from check_landsat_rail import TO_UTM, TO_LL, modern_connections, read
from binsui_track_matching import usable_station, old_gaoling, old_east, active_binsui
from landsat_rail_image import features, mask, texture, trace, load_scene, register, ITEM, REFERENCE

# Targets, withheld reference intervals, and training intervals are disjoint.
GROUPS = {
    "哈尔滨": (["M01"], ["M02","M03"], ["M04"]),
    "玉泉": (["M09+M10"], ["M08"], ["M11"]),
    "平山": (["M12+M13"], ["M14"], ["M15"]),
    "乌吉密": (["M16+M17"], ["M18"], []),
    "高岭子": (["M29","D04","D05","D06","D07"], ["M27","M28","D01","D02","D03"], []),
    "海林": (["M35","M36"], ["M33","M37"], ["M34"]),
    "牡丹江": (["M40","M41","M42"], ["M38","M39"], []),
    "穆棱": (["M43","M44","M45","M46","M47"], ["M48"], []),
    "绥芬河": (["M53","M54","M55"], ["M50","M52"], ["M51"]),
}
REGION = {"哈尔滨":"西","玉泉":"西","平山":"西","乌吉密":"西","高岭子":"中","海林":"中",
          "牡丹江":"东","穆棱":"东","绥芬河":"东"}
PILOT = ROOT/"outputs/yabuli_zhishan/1985影像寻线"
CACHE = ROOT/"tmp/全线影像试验"
def write_json(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
def csv_file(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
def inputs():
    folder=ROOT/"outputs/full_line_matching"
    refs={f["properties"]["start"]:f for f in read(ROOT/"outputs/1985区段推断.geojson")["features"]}
    sta={s["id"]:s for s in read(folder/"inputs.json")["stations"]}
    reviews=read(folder/"核查摘要.json")["reviews"]
    rail=read(ROOT/"data/raw/station_matching/full_line/track_ways.json")["elements"]
    previous=read(PILOT/"影像支持的新增区段.geojson")["features"]
    wanted={i for i,f in refs.items() if f["geometry"] is None}-{f["properties"]["id"] for f in previous}
    planned=[k for targets,_,_ in GROUPS.values() for job in targets for k in job.split("+")]
    if len(planned)!=25 or set(planned)!=wanted:
        raise ValueError("Source-table intervals or the baseline have changed")
    return refs,sta,reviews,rail

def geometry(f):
    return transform(TO_UTM,shape(f["geometry"]))
def site_choices(s,sta,reviews):
    chosen=reviews[s]["chosen"]
    out=[]
    for c in sta[s]["candidates"]:
        if not usable_station(c) or (chosen and c["id"]!=chosen):
            continue
        out.append((c["id"],c["name"],Point(TO_UTM(c["lon"],c["lat"]))))
    return out

def jobs_for(block,refs,sta,reviews,rail):
    jobs={}
    for k in GROUPS[block][0]:
        ids=k.split("+")
        end=refs[ids[-1]]["properties"]["end"]
        hist=sum(refs[i]["properties"]["historical_km"] for i in ids)
        options=[]
        for a,b in product(site_choices(ids[0],sta,reviews),site_choices(end,sta,reviews)):
            first,last=a[2],b[2]
            fixed=0.
            retained=None
            if k=="M29":
                old=next(w for w in rail if old_gaoling(w.get("tags",{})) and len(w.get("geometry",[]))>20)
                line=LineString([TO_UTM(pt["lon"],pt["lat"]) for pt in old["geometry"]])
                retained=substring(line,line.project(first),line.project(last))
                fixed=retained.length
                first=Point(retained.coords[-1])
            options.append(dict(ids=[a[0],b[0]],names=[a[1],b[1]],a=first,b=last,retained=retained,
                                hist=hist,fixed=fixed,chord=first.distance(last),
                                possible=(first.distance(last)+fixed)/1000 <= hist+min(.8,.08*hist)))
        if not options:
            raise ValueError(f"No outer station pair for {k}")
        jobs[k]=options
    return jobs

def grid_for(block):
    west,south,east,north=transform_bounds("EPSG:4326","EPSG:32652",*BLOCKS[block],densify_pts=21)
    # Align boundaries with Landsat's native 30 m UTM grid; pixel centres are multiples of 30.
    left=math.floor((west-15)/30)*30+15
    top=math.ceil((north-15)/30)*30+15
    return Affine(30,0,left,0,-30,top),(math.ceil((top-south)/30),math.ceil((east-left)/30))

def load_chip(block,item):
    grid,size=grid_for(block)
    if block=="高岭子" and item==ITEM:
        from rasterio.warp import reproject
        key=CACHE/"高岭子五月配准.npz"
        if key.exists():
            with np.load(key) as cached:
                return cached["bands"], cached["valid"]
        bands,v,source=load_scene(ITEM)
        ref,vr,_=load_scene(REFERENCE)
        bands,v,alignment=register(bands,ref,v,vr)
        if alignment["after_p90_m"]>60:
            raise ValueError("May 14 T2 registration did not reproduce the pilot")
        def cut(arr):
            target=np.zeros(size,arr.dtype)
            reproject(arr,target,src_transform=source,dst_transform=grid,src_crs="EPSG:32652",dst_crs="EPSG:32652",
                      resampling=Resampling.nearest)
            return target
        out=np.stack([cut(b) for b in bands])
        valid=cut(v.astype("uint8")).astype(bool)
        np.savez_compressed(key,bands=out,valid=valid)
        return out,valid
    path=RAW/block/(item+".tif")
    info=read(path.with_suffix(".source.json"))
    if info["item"]!=item or list(BLOCKS[block])!=info["west_south_east_north"]:
        raise ValueError(f"Wrong chip for {block}")
    with rasterio.open(path) as src, WarpedVRT(src,crs="EPSG:32652",transform=grid,height=size[0],
                                               width=size[1],resampling=Resampling.nearest) as ds:
        raw=ds.read()
    valid=((raw[6]&59)==0)&((raw[7]&607)==0)&(raw[:6]!=0).all(axis=0)
    return raw[:6].astype("float32")*np.float32(info["reflectance_mult"])+np.float32(info["reflectance_add"]), valid

def registration(bands1,valid1,bands2,valid2):
    # Both source products are T1. Check native geolocation on independent surface patches.
    ref,other=texture(bands1[2]),texture(bands2[2])
    delta=[]
    h,w=valid1.shape
    half,search=19,10
    for y in np.linspace(42,h-43,7,dtype=int):
        for x in np.linspace(42,w-43,10,dtype=int):
            if not valid1[y-half:y+half+1,x-half:x+half+1].all():
                continue
            crop=np.s_[y-half-search:y+half+search+1,x-half-search:x+half+search+1]
            if not valid2[crop].all():
                continue
            corr=match_template(other[crop],ref[y-half:y+half+1,x-half:x+half+1])
            a,b=np.unravel_index(corr.argmax(),corr.shape)
            peak=corr[a,b]
            corr[max(0,a-3):a+4,max(0,b-3):b+4]=-2
            if peak>=.48 and peak-corr.max()>.05 and max(abs(a-search),abs(b-search))<search:
                delta.append(30*np.hypot(a-search,b-search))
    return {"patches":len(delta),"median_m":round(float(np.median(delta)),1) if delta else None,
            "p90_m":round(float(np.percentile(delta,90)),1) if delta else None}

def distractors(bounds):
    pbf=next((ROOT/"data/raw/geofabrik").glob("*.osm.pbf"))
    layer=pyogrio.read_dataframe(pbf,layer="lines",bbox=bounds,columns=["highway","waterway"],
            where="highway IN ('motorway','trunk','primary','secondary','tertiary') OR waterway IN ('river','stream')")
    return [[transform(TO_UTM,g) for g in layer.loc[layer[k].notna(),"geometry"]] for k in ["highway","waterway"]]

def train(refs,all_jobs,items,roads):
    # Draw samples only on five GIS segments. Withheld curves and target corridors are masked.
    checks=[geometry(refs[i]) for _,hold,_ in GROUPS.values() for i in hold]
    corridors=[LineString([o["a"],o["b"]]) for jobs in all_jobs.values() for opts in jobs.values()
               for o in opts if o["possible"]]
    excluded=unary_union(checks+corridors).buffer(1000)
    rng=np.random.default_rng(1985)
    xs,ys,log=[],[],[]
    for block,(_,_,donors) in GROUPS.items():
        if not donors:
            continue
        grid,size=grid_for(block)
        donors_geom=[geometry(refs[k]) for k in donors]
        study=unary_union([substring(line,800,line.length-800) for line in donors_geom]).difference(excluded)
        allowed=mask([study.buffer(1000).difference(excluded)],size,grid)
        train_pixels=mask([study],size,grid)
        dist=nd.distance_transform_edt(~train_pixels)*30
        road=mask(roads[block][0]+roads[block][1],size,grid)
        for item in items[block]:
            bands,valid=load_chip(block,item)
            use=valid & allowed
            positive=np.flatnonzero(use & (dist<=30))
            near=np.flatnonzero(use & (dist>=120) & (dist<=500))
            hard=np.flatnonzero(use & road & (dist>=120))
            pos=rng.choice(positive,min(750,len(positive)),replace=False)
            neg=np.union1d(rng.choice(near,min(len(pos),len(near)),replace=False),
                           rng.choice(hard,min(len(pos),len(hard)),replace=False))
            if min(len(pos),len(neg))<40:
                log.append(dict(block=block,ids=donors,item=item,rail=0,background=0))
                continue
            cube=features(bands).reshape(-1,17)
            xs.append(cube[np.r_[pos,neg]])
            ys.append(np.arange(len(pos)+len(neg))<len(pos))
            log.append(dict(block=block,ids=donors,item=item,rail=len(pos),background=len(neg)))
    forest=RandomForestClassifier(n_estimators=80,max_depth=9,min_samples_leaf=6,class_weight="balanced",
                                  n_jobs=4,random_state=1985)
    forest.fit(np.concatenate(xs),np.concatenate(ys))
    return forest,log

def predict(forest,bands,valid):
    flat=features(bands).reshape(-1,17)
    result=np.empty(len(flat),np.float32)
    for start in range(0,len(flat),120000):
        result[start:start+120000]=forest.predict_proba(flat[start:start+120000])[:,1]
    score=nd.gaussian_filter(result.reshape(valid.shape),.65)
    score[~valid]=np.nan
    return score
def sample(line):
    return shapely.line_interpolate_point(line,np.arange(60,line.length-59,30))
def match(a,b):
    return min(float(np.mean(shapely.distance(sample(k),v)<=60)) for k,v in [(a,b),(b,a)])
def indexes(grid,pts):
    c,r=(~grid)*(shapely.get_x(pts),shapely.get_y(pts))
    return np.floor(r).astype(int),np.floor(c).astype(int)
def values(raster,grid,points):
    rr,cc=indexes(grid,points)
    inside=(rr>=0)&(rr<raster.shape[0])&(cc>=0)&(cc<raster.shape[1])
    vals=np.full(len(rr),np.nan)
    vals[inside]=raster[rr[inside],cc[inside]]
    return vals
def sides(line,score,grid):
    at=np.arange(60,line.length-59,30)
    q=lambda d:shapely.get_coordinates(shapely.line_interpolate_point(line,d))
    xy=q(at)
    tangent=q(at+30)-q(at-30)
    norm=np.linalg.norm(tangent,axis=1)
    unit=tangent[:,::-1]*[-1,1]/np.maximum(norm[:,None],1e-7)
    v=np.array([values(score,grid,shapely.points(xy+dist*unit)) for dist in [0,-240,-120,120,240]])
    use=np.isfinite(v).all(axis=0)
    return float(np.mean(v[0,use]>np.median(v[1:,use],axis=0))) if use.sum()>=5 else 0.
def trace_checked(a,b,score,grid):
    rr,cc=indexes(grid,[a,b])
    if ((rr<0)|(rr>=score.shape[0])|(cc<0)|(cc>=score.shape[1])).any():
        return None
    return trace(a.coords[0],b.coords[0],score,grid)
def combine(option,line):
    return LineString([*option["retained"].coords,*list(line.coords)[1:]]) if option["retained"] is not None else line

def independent_references(jobs,rails):
    items={f"{k}_{i}":(o["a"],o["b"],None) for k,opts in jobs.items() for i,o in enumerate(opts) if o["possible"]}
    refs=defaultdict(dict)
    for k,line in modern_connections(items,rails).items():
        refs[k]["现代具名铁路"]=line
    # Reuse endpoint and connectivity matching on the explicitly named historical network.
    from binsui_track_matching import RailNetwork
    sites={k+s:dict(kind="station",lon=TO_LL(v.x,v.y)[0],lat=TO_LL(v.x,v.y)[1])
           for k,(a,b,_) in items.items() for s,v in (("a",a),("b",b))}
    net=RailNetwork("old",rails,sites,lambda tags:old_east(tags) or old_gaoling(tags))
    for k in items:
        found=[]
        for (i,dx),(j,dy) in product(net.nodes.get(k+"a",{}).items(),net.nodes.get(k+"b",{}).items()):
            path,length=net.shortest(i,j)
            if len(path)>1:
                found.append((dx+dy,length,path))
        if found:
            path=min(found)[2]
            refs[k]["具名废旧铁路"]=LineString([TO_UTM(*net.coords[n]) for n in path])
    return refs

def mapped_rail_raster(block,rail,size,grid):
    # Independent, post-prediction check. Include parallel tracks and unnamed railway
    # fragments without assuming that touching 60 m buffers imply a connected railway.
    region=transform(TO_UTM,box(*BLOCKS[block])).buffer(300)
    geoms=[]
    for w in rail:
        tags=w.get("tags",{})
        if tags.get("service") or tags.get("railway") not in {"rail","abandoned","disused","razed","dismantled"}:
            continue
        coords=[TO_UTM(pt["lon"],pt["lat"]) for pt in w.get("geometry",[])]
        if len(coords)>=2:
            line=LineString(coords)
            if line.intersects(region):
                geoms.append(line)
    return mask([g.buffer(60) for g in geoms],size,grid)
def measure(o,scores,grid,rail_refs,road_masks,rail_raster):
    chord=LineString([o["a"],o["b"]])
    paths=[trace_checked(o["a"],o["b"],s,grid) if o["possible"] else None for s in scores]
    use=[j for j,p in enumerate(paths) if p is not None]
    out=dict(sites=o["ids"],names=o["names"],within_range=o["possible"],chord_km=round(o["chord"]/1000,3),
             retained_km=round(o["fixed"]/1000,3),lengths_km=[round((p.length+o["fixed"])/1000,3) if p is not None else None for p in paths],
             available=use,overlap=None,sides=None,curve_points=0,curve_repeat=None,road=None,water=None,
             rail_ref=None,rail_overlap=None,rail_km=None,straight_overlap=None,mapped_rail_share=None,max_unmapped_m=None)
    if not use:
        return out, paths
    lead=paths[use[0]]
    out["straight_overlap"]=round(match(lead,chord),4)
    pts=sample(lead)
    bends=pts[shapely.distance(pts,chord)>60]
    out["curve_points"]=len(bends)
    out["road"],out["water"]=[round(max(float(np.nanmean(values(r,grid,sample(paths[i])))) for i in use),4)
                             for r in road_masks]
    shares=[]; missing=[]
    for i in use:
        hit=values(rail_raster,grid,sample(paths[i]))==1
        edges=np.diff(np.r_[False,~hit,False].astype(int))
        runs=np.where(edges==-1)[0]-np.where(edges==1)[0]
        shares.append(float(hit.mean()))
        missing.append(int(max(runs,default=0)*30))
    out.update(mapped_rail_share=round(min(shares),4),max_unmapped_m=max(missing))
    matches=[(min(match(paths[i],ref) for i in use),name,(ref.length+o["fixed"])/1000) for name,ref in rail_refs.items()]
    if matches:
        share,name,km=max(matches,key=lambda x:(x[0],-abs(x[2]-o["hist"])))
        out.update(rail_ref=name,rail_overlap=round(share,4),rail_km=round(km,3))
    if len(use)>=2:
        out["overlap"]=round(min(match(paths[i],paths[j]) for i,j in combinations(use,2)),4)
        out["sides"]=round(min(sides(paths[i],scores[j],grid) for i,j in permutations(use,2)),4)
        out["curve_repeat"]=round(min(float(np.mean(shapely.distance(bends,paths[j])<=60)) for j in use[1:]),4) if len(bends) else None
    return out, paths

def coord_geometry(line):
    return mapping(transform(TO_LL,line)) if line is not None else None
def evaluate():
    OUT.mkdir(parents=True,exist_ok=True)
    CACHE.mkdir(parents=True,exist_ok=True)
    refs,sta,reviews,rail=inputs()
    items={b:read(RAW/b/"质量筛选.json")["selected"][:] for b in GROUPS}
    # Reuse the geometrically corrected May 14 observation for the pilot, alongside the
    # two clearest new/native acquisitions. Prefer the original reference date for a direct comparison.
    best_other=next(i for i in items["高岭子"] if i!=REFERENCE)
    items["高岭子"]=[REFERENCE,ITEM,best_other]
    jobs={b:jobs_for(b,refs,sta,reviews,rail) for b in GROUPS}
    roads={b:distractors(BLOCKS[b]) for b in GROUPS}
    print("training",flush=True)
    forest,training=train(refs,jobs,items,roads)
    all_geom=[]; controls=[]; measurements={}; align={}; quality={}
    for b,(target_ids,hold,_) in GROUPS.items():
        print("checking",b,flush=True)
        grid,size=grid_for(b)
        chips=[load_chip(b,i) for i in items[b]]
        quality[b]=[round(float(v.mean()),4) for _,v in chips]
        align[b]={f"{i}-{j}":registration(*chips[i],*chips[j]) for i,j in combinations(range(len(chips)),2)}
        scores=[predict(forest,bands,v) for bands,v in chips]
        road_masks=[]
        for geoms in roads[b]:
            pix=mask(geoms,size,grid)
            road_masks.append(nd.distance_transform_edt(~pix)*30<=60 if pix.any() else np.zeros(size,bool))
        rail_raster=mapped_rail_raster(b,rail,size,grid)
        independent=independent_references(jobs[b],rail)
        for k in hold:
            ref=geometry(refs[k])
            a,e=Point(ref.coords[0]),Point(ref.coords[-1])
            paths=[trace_checked(a,e,s,grid) for s in scores]
            matches=[round(match(p,ref),4) if p is not None else None for p in paths]
            controls.append(dict(block=b,region=REGION[b],id=k,name=refs[k]["properties"]["names"],items=items[b],
                                 ref_km=round(ref.length/1000,3),matches=matches,straight=round(match(LineString([a,e]),ref),4),
                                 usable=sum(m is not None for m in matches),
                                 passed=sum(m is not None for m in matches)>=2 and min(m for m in matches if m is not None)>=.7))
        for k in target_ids:
            measurements[k]=dict(block=b,items=items[b],options=[])
            for idx,o in enumerate(jobs[b][k]):
                if k=="D07":
                    # Inspect the surface imagery and portals for context. Do not fit a fictitious line through the mountain.
                    out=dict(sites=o["ids"],names=o["names"],portal_clear=[
                        [bool(values(v,grid,[pt])[0]==1) for pt in [o["a"],o["b"]]] for _,v in chips],
                        available=[],within_range=o["possible"],lengths_km=[],chord_km=round(o["chord"]/1000,3),overlap=None)
                    paths=[]
                else:
                    out,paths=measure(o,scores,grid,independent.get(f"{k}_{idx}",{}),road_masks,rail_raster)
                out["anchor_coords"]=[list(TO_LL(p.x,p.y)) for p in [o["a"],o["b"]]]
                out["site_coords"]=[list(TO_LL(*(Point(o["retained"].coords[0]) if i==0 and o["retained"] is not None else p).coords[0]))
                                    for i,p in enumerate([o["a"],o["b"]])]
                measurements[k]["options"].append(out)
                for j,line in enumerate(paths):
                    if line is not None:
                        all_geom.append(dict(type="Feature",properties=dict(job=k,option=idx,item=items[b][j],
                            date=items[b][j].split("_")[3],part="影像搜索路径",sites=o["ids"]),geometry=coord_geometry(line)))
                if o["retained"] is not None:
                    all_geom.append(dict(type="Feature",properties=dict(job=k,option=idx,part="已记载旧轨迹"),geometry=coord_geometry(o["retained"])))
        write_json(CACHE/(b+"_partial.json"),dict(quality=quality[b],align=align[b],controls=[v for v in controls if v["block"]==b],
                                                   measurements={k:measurements[k] for k in target_ids}))
    write_json(OUT/"寻线试验.json",dict(items=items,training=training,registration=align,clear=quality,
                                    controls=controls,measurements=measurements))
    write_json(OUT/"仅供核查的影像路径.geojson",dict(type="FeatureCollection",features=all_geom))
    print("checked",len(measurements),"search corridors",len(controls),"holdouts",flush=True)

if __name__=="__main__":
    evaluate()
