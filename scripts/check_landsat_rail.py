"""Evaluate image-only paths and two gaps in a mapped old track, without training inside the pilot."""
import csv
import json
import os
import sys
from pathlib import Path

# A venv layered on a Conda installation needs the parent PROJ database.
proj = Path(sys.base_prefix) / "share/proj"
if (proj / "proj.db").exists():
    os.environ.setdefault("PROJ_DATA", str(proj))

import numpy as np
import pyogrio
import rasterio
from pyproj import Transformer
from rasterio.transform import from_bounds
from rasterio.warp import reproject, Resampling, transform_bounds
from scipy.ndimage import distance_transform_edt
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import substring, transform, unary_union

from fetch_landsat_rail_pilot import EXTENT, ITEM, ROOT, scene_path
from landsat_rail_image import (PIXEL, REFERENCE, cross_support, fit_scores, load_scene, mask,
                                overlap, register, samples, trace)
from binsui_track_matching import RailNetwork, active_binsui

OUT = ROOT / "outputs/yabuli_zhishan/1985影像寻线"
PILOT_BOUNDS = (128.57, 44.78, 129.08, 44.98)
TO_UTM = Transformer.from_crs(4326, 32652, always_xy=True).transform
TO_LL = Transformer.from_crs(32652, 4326, always_xy=True).transform
TRAIN = ("M24", "M25", "M30", "M31")
CONTROL = ("M27", "M28", "D01", "D02", "D03")
GAPS = ("M26", "M29", "D04", "D05", "D06", "D07")
THIRD = "LT05_L2SP_117029_19850521_02_T1"


def read(path):
    return json.loads(path.read_text())


def csv_out(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def data():
    full = ROOT / "outputs/full_line_matching"
    ref = {f["properties"]["start"]: f for f in read(ROOT / "outputs/1985区段推断.geojson")["features"]}
    audit = read(full / "核查摘要.json")
    points = {}
    for station, rev in audit["reviews"].items():
        if rev["chosen"]:
            c = next(v for v in rev["candidates"] if v["id"] == rev["chosen"])
            points[station] = Point(TO_UTM(c["lon"], c["lat"]))
    railways = read(ROOT / "data/raw/station_matching/full_line/track_ways.json")["elements"]
    old = [w for w in railways if w["id"] in audit["reference_ways"]["gaoling"]]
    if len(old) != 1:
        raise ValueError("Inspect the topology of the new Gaolingzi old-track snapshot")
    old = LineString([TO_UTM(pt["lon"], pt["lat"]) for pt in old[0]["geometry"]])
    layer = pyogrio.read_dataframe(next((ROOT / "data/raw/geofabrik").glob("*.osm.pbf")), layer="lines",
        bbox=EXTENT, columns=["highway", "waterway"], where="highway IN ('motorway','trunk','primary','secondary','tertiary') OR waterway IN ('river','stream')")
    roads = [transform(TO_UTM, g) for g in layer.loc[layer.highway.notna(), "geometry"]]
    rivers = [transform(TO_UTM, g) for g in layer.loc[layer.waterway.notna(), "geometry"]]
    return ref, points, old, roads, rivers, railways


def rgb_product(name, bands, valid, grid):
    # Identical bounds as the existing historical/modern viewer. Brightness stretch is for display only.
    west, south, east, north = transform_bounds("EPSG:4326", "EPSG:3857", *PILOT_BOUNDS)
    target = from_bounds(west, south, east, north, 1344, 744)
    path = OUT / name
    with rasterio.open(path, "w", driver="GTiff", width=1344, height=744, count=3, dtype="uint8",
                       transform=target, crs="EPSG:3857", compress="deflate", photometric="RGB") as ds:
        for i, band in enumerate((2, 1, 0), 1):
            v = bands[band]
            lo, hi = np.percentile(v[valid], (1, 99))
            src = np.where(valid, 1+np.rint(254*np.clip((v-lo)/(hi-lo), 0, 1)**.80), 0).astype("uint8")
            reproject(src, rasterio.band(ds, i), src_transform=grid, src_crs="EPSG:32652",
                      src_nodata=0, dst_nodata=0, resampling=Resampling.nearest)
    return path


def line_feature(line, props):
    return {"type": "Feature", "properties": props, "geometry": mapping(transform(TO_LL, line))}


def result_paths(a, b, scores, grid):
    return tuple(trace(a.coords[0], b.coords[0], s, grid) for s in scores)


def gap_tests(ref, points, old):
    jobs = {}
    for k in GAPS:
        prop = ref[k]["properties"]
        a, b = points[k], points[prop["end"]]
        retained = None
        if k in ("M26", "M29"):
            sa, sb = old.project(a), old.project(b)
            retained = substring(old, sa, sb)
            # Keep the documented fragment. Predict only the open connection at its actual tip.
            if k == "M26":
                b = Point(retained.coords[0])
            else:
                a = Point(retained.coords[-1])
        jobs[k] = (a, b, retained)
    return jobs


def rail_controls(ref, jobs, scores, grid):
    rows = []
    sizes = {"整段": None, "短缺口": jobs["M29"][0].distance(jobs["M29"][1]),
             "长缺口": jobs["M26"][0].distance(jobs["M26"][1])}
    for k in CONTROL:
        line = transform(TO_UTM, shape(ref[k]["geometry"]))
        for typ, size in sizes.items():
            held = line if size is None else substring(line, (line.length-size)/2, (line.length+size)/2)
            a, b = Point(held.coords[0]), Point(held.coords[-1])
            may, nov = result_paths(a, b, scores, grid)
            m = overlap(may, held) if may is not None else 0.
            n = overlap(nov, held) if nov is not None else 0.
            straight = overlap(LineString([a, b]), held)
            rows.append({"区段": ref[k]["properties"]["names"], "编号": k, "检验": typ,
                         "参考长度米": round(held.length), "直连与参考线重合百分比": round(100*straight, 1),
                         "五月与参考线重合百分比": round(100*m, 1), "十一月与参考线重合百分比": round(100*n, 1),
                         "两日期均达70%": int(min(m, n) >= .70)})
    return rows


def pixel_fraction(line, raster, grid):
    xy = np.array([line.interpolate(s).coords[0] for s in samples(line)])
    c, r = (~grid) * (xy[:, 0], xy[:, 1])
    return float(raster[r.astype(int), c.astype(int)].mean())


def modern_connections(jobs, railways):
    """Independent GIS comparator. Choose a connected track by endpoint proximity, without book mileage."""
    sites = {}
    for key, (a, b, _) in jobs.items():
        for suffix, point in (("a", a), ("b", b)):
            lon, lat = TO_LL(point.x, point.y)
            sites[key+suffix] = dict(kind="station", lon=lon, lat=lat)
    net = RailNetwork("modern", railways, sites, active_binsui)
    refs = {}
    for key in jobs:
        options = []
        for i, dx in net.nodes.get(key+"a", {}).items():
            for j, dy in net.nodes.get(key+"b", {}).items():
                path, length = net.shortest(i, j)
                if len(path) > 1:
                    options.append((dx+dy, length, path))
        if options:
            _, _, route = min(options)
            refs[key] = LineString([TO_UTM(*net.coords[n]) for n in route])
    return refs


def evaluate():
    OUT.mkdir(parents=True, exist_ok=True)
    may, may_valid, grid = load_scene(ITEM)
    nov, nov_valid, grid_n = load_scene(REFERENCE)
    if grid != grid_n or may_valid.shape != nov_valid.shape:
        raise ValueError("Scene grids differ")
    may, may_valid, reg = register(may, nov, may_valid, nov_valid)
    print("Registration", reg, flush=True)
    ref, points, old, roads, rivers, railways = data()
    jobs = gap_tests(ref, points, old)
    modern = modern_connections(jobs, railways)
    lines = {k: transform(TO_UTM, shape(ref[k]["geometry"])) for k in TRAIN+CONTROL}
    pilot_points = [points[z] for k in GAPS+CONTROL for z in (k, ref[k]["properties"]["end"])]
    excluded = box(*unary_union(pilot_points).bounds).buffer(1000).union(unary_union([lines[k] for k in CONTROL]).buffer(1000))
    outside = ~mask([excluded], may_valid.shape, grid)
    train_mask = mask([lines[k].difference(excluded) for k in TRAIN], may_valid.shape, grid)
    road_mask, river_mask = (mask(items, may_valid.shape, grid) for items in (roads, rivers))
    road60, river60 = (distance_transform_edt(~s)*PIXEL <= 60 for s in (road_mask, river_mask))
    scores, train_log = [], {}
    for scene, bands, valid in (("05-14", may, may_valid), ("11-06", nov, nov_valid)):
        prob, train_log[scene] = fit_scores(bands, valid, train_mask, outside, road_mask | river_mask)
        scores.append(prob)
        rgb_product(scene+"配准真彩.tif", bands, valid, grid)
        print(scene, train_log[scene], flush=True)
    with rasterio.open(OUT/"两期影像铁路相似度.tif", "w", driver="GTiff", dtype="uint8", count=2,
                       width=may.shape[2], height=may.shape[1], crs="EPSG:32652", transform=grid,
                       nodata=255, tiled=True, compress="deflate") as ds:
        for i, s in enumerate(scores, 1):
            ds.write(np.where(np.isfinite(s), np.rint(100*s), 255).astype("uint8"), i)
            ds.set_band_description(i, ["1985-05-14", "1985-11-06"][i-1])

    controls = rail_controls(ref, jobs, scores, grid)
    csv_out("盲测区段.csv", controls)
    # Independent follow-up for the western bend. Freeze the two-date output and the classifier settings.
    third, third_valid, grid3 = load_scene(THIRD)
    if grid3 != grid:
        raise ValueError("Unexpected grid for the third date")
    third, third_valid, third_registration = register(third, nov, third_valid, nov_valid, keep_native=True)
    confirm, train_log["05-21"] = fit_scores(third, third_valid, train_mask, outside, road_mask | river_mask)
    rgb_product("05-21配准真彩.tif", third, third_valid, grid)
    rows, candidates, promoted = [], [], []
    for k, (a, b, retained) in jobs.items():
        prop = ref[k]["properties"]
        hist = prop["historical_km"]
        known = retained.length if retained is not None else 0.
        row = {"区段": prop["names"], "编号": k, "史料公里": hist, "保留旧轨迹公里": round(known/1000, 3),
               "缺口直距米": round(a.distance(b)), "仅直连缺口的全段公里": round((known+a.distance(b))/1000, 3),
               "五月推测全段公里": "", "十一月推测全段公里": "", "两期缺口重合百分比": "",
               "异期对照侧向辨别百分比": "", "五月路径邻近道路百分比": "", "五月路径邻近河流百分比": "",
               "同尺度盲测通过数": "", "同尺度直连通过数": "", "五月路径与直连重合百分比": "",
               "五月路径偏离直线最远米": "", "仅用现轨接旧线的全段公里": "", "五月路径与独立现轨重合百分比": "",
               "5月21日复查全段公里": "", "三期最小重合百分比": "", "独立影像重现弯曲部分百分比": "",
               "弯曲检验样本数": "", "独立影像沿线强于侧向百分比": "", "两期初筛": "", "初筛依据": "", "判定": "", "依据": ""}
        rows.append(row)
        if retained is not None:
            candidates.append(line_feature(retained, dict(id=k, name=prop["names"], role="mapped_fragment", source="OSM way 602758507")))
        if k == "D07":
            row.update({"仅直连缺口的全段公里": "", "判定": "地下段待核", "依据": "杜草双隧道的地下线位无法从地表反射影像判定"})
            continue
        may_path, nov_path = result_paths(a, b, scores, grid)
        if may_path is None or nov_path is None:
            row.update({"判定": "待核", "依据": "有效像元未贯通两端"})
            continue
        typ = {"M26": "长缺口", "M29": "短缺口"}.get(k, "整段")
        ctrl = [r for r in controls if r["检验"] == typ]
        passed = [r for r in ctrl if r["两日期均达70%"]]
        lengths = [(known+l.length)/1000 for l in (may_path, nov_path)]
        reproducibility = overlap(may_path, nov_path)
        straight = LineString([a, b])
        neutral_overlap = overlap(may_path, straight)
        side = min(cross_support(may_path, scores[1], grid), cross_support(nov_path, scores[0], grid))
        road, water = (pixel_fraction(may_path, r, grid) for r in (road60, river60))
        reasons = []
        if reg["after_p90_m"] > 60:
            reasons.append("配准检验超过两像元")
        if len(passed) < 3 or not any(r["编号"][0] == k[0] for r in passed):
            reasons.append("相同尺度盲测不足")
        if not all(abs(h-hist) <= min(.8, .08*hist) for h in lengths):
            reasons.append("影像路径的全段里程未同时对上史料")
        if reproducibility < .70:
            reasons.append("两个日期没有重现同一走向")
        if side < .65:
            reasons.append("另一日期沿线信号与两侧区分不足")
        if max(road, water) >= .50:
            reasons.append("有半数以上像点贴近已知道路或河流")
        first_status = "两期初筛通过" if not reasons else "两期初筛待核"
        row.update({"五月推测全段公里": round(lengths[0], 3), "十一月推测全段公里": round(lengths[1], 3),
                    "两期缺口重合百分比": round(100*reproducibility, 1), "异期对照侧向辨别百分比": round(100*side, 1),
                    "五月路径邻近道路百分比": round(100*road, 1), "五月路径邻近河流百分比": round(100*water, 1),
                    "同尺度盲测通过数": f"{len(passed)}/{len(ctrl)}",
                    "同尺度直连通过数": f"{sum(r['直连与参考线重合百分比'] >= 70 for r in ctrl)}/{len(ctrl)}",
                    "五月路径与直连重合百分比": round(100*neutral_overlap, 1),
                    "五月路径偏离直线最远米": round(may_path.hausdorff_distance(straight)),
                    "两期初筛": first_status, "初筛依据": "、".join(reasons) or "两期影像、对照与史料里程相符"})
        if k in modern:
            row["仅用现轨接旧线的全段公里"] = round((modern[k].length+known)/1000, 3)
            row["五月路径与独立现轨重合百分比"] = round(100*overlap(may_path, modern[k]), 1)
        status = "影像支持的推测" if not reasons else "影像线索待核"
        evidence = row["初筛依据"]
        if neutral_overlap >= .95:
            status, evidence = "直连相容，待核", "仅凭两个端点直连即可复现五月路径，无法辨认独立的线形"
        follow = trace(a.coords[0], b.coords[0], confirm, grid)
        if follow is not None:
            third_length = (known+follow.length)/1000
            cross = min(reproducibility, overlap(follow, may_path), overlap(follow, nov_path))
            bend = [may_path.interpolate(q) for q in samples(may_path) if may_path.interpolate(q).distance(straight) > 60]
            hit = float(np.mean([q.distance(follow) <= 60 for q in bend])) if bend else 0.
            win = cross_support(may_path, confirm, grid)
            row.update({"5月21日复查全段公里": round(third_length, 3), "三期最小重合百分比": round(100*cross, 1),
                        "独立影像重现弯曲部分百分比": round(100*hit, 1), "弯曲检验样本数": len(bend),
                        "独立影像沿线强于侧向百分比": round(100*win, 1)})
            # For the specific follow-up, require both a third dated trace of the actual bend and
            # a continuous withheld GIS track. Neither dataset selected the initial two image paths.
            independent = (k in modern and overlap(may_path, modern[k]) >= .70 and overlap(follow, modern[k]) >= .70
                           and abs((known+modern[k].length)/1000-hist) <= min(.8, .08*hist))
            if (set(reasons) <= {"相同尺度盲测不足"} and third_registration["after_p90_m"] <= 60
                    and abs(third_length-hist) <= min(.8, .08*hist) and cross >= .70
                    and len(bend) >= 10 and hit >= .70 and win >= .65 and independent):
                status = "三景支持的推测"
                evidence = "5月21日单独重现偏离直线的弯道，且与独立检查的连通铁路和史料里程相符"
            candidates.append(line_feature(follow, dict(id=k, name=prop["names"], role="image_path", date="05-21", status=status)))
        row.update({"判定": status, "依据": evidence})
        for date, line in (("05-14", may_path), ("11-06", nov_path)):
            candidates.append(line_feature(line, dict(id=k, name=prop["names"], role="image_path", date=date, status=status)))
        if status in ("三景支持的推测", "影像支持的推测"):
            if k == "M26":
                full = LineString([*may_path.coords, *list(retained.coords)[1:]])
            elif k == "M29":
                full = LineString([*retained.coords, *list(may_path.coords)[1:]])
            else:
                full = may_path
            dates = [ITEM, REFERENCE] + ([THIRD] if status == "三景支持的推测" else [])
            promoted.append(line_feature(full, dict(id=k, name=prop["names"], status=status, evidence=row,
                source=prop["source"], source_cells=prop["source_cells"], image_items=dates, native_pixel_m=PIXEL,
                retained_osm_way=602758507 if retained is not None else None,
                attribution="USGS Landsat Collection 2 and © OpenStreetMap contributors")))
    for k in CONTROL:
        candidates.append(line_feature(lines[k], dict(id=k, name=ref[k]["properties"]["names"], role="control")))
    for idx in sorted({sid for k in GAPS+CONTROL for sid in (k, ref[k]["properties"]["end"])}):
        names = ref[idx]["properties"]["names"].split("—") if idx in ref else []
        if not names:
            names = [next(f["properties"]["names"].split("—")[1] for f in ref.values() if f["properties"]["end"] == idx)]
        candidates.append(line_feature(points[idx], dict(id=idx, name=names[0], role="station_candidate")))
    csv_out("待核区段影像对照.csv", rows)
    for name, fs in (("寻线线索", candidates), ("影像支持的新增区段", promoted)):
        (OUT/(name+".geojson")).write_text(json.dumps(dict(type="FeatureCollection", features=fs), ensure_ascii=False))
    metrics = dict(registration=reg, third_registration=third_registration, training=train_log, training_sections=[ref[k]["properties"]["names"] for k in TRAIN],
                   training_km_outside_pilot=round(sum(lines[k].difference(excluded).length for k in TRAIN)/1000, 3),
                   qa_valid_percent={date: round(float(m.mean()*100), 2) for date, m in (("may_aligned", may_valid), ("nov", nov_valid))},
                   reference_scene_rmse_m=float(read(scene_path(REFERENCE).with_suffix(".source.json"))["geometric_rmse_m"]),
                   targets=len(rows), surface_traced=sum(r["五月推测全段公里"] != "" for r in rows), promoted=len(promoted))
    (OUT/"试验统计.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False)+"\n")
    for r in rows:
        print(r, flush=True)


if __name__ == "__main__":
    evaluate()
