"""Check station candidates against both historical intervals along one connected railway."""
import hashlib
import json
from collections import defaultdict
from functools import cache
from itertools import pairwise, product

from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from build_working_map import write_csv
from infer_1985 import MAX_ERROR_M, MAX_ERROR_RATIO, SNAP_M, graph, route
from prepare_kaidao_candidates import OUT, ROOT, save

RAIL = {"station", "former_station"}


def snap_to_track(elements, candidates):
    return project_on_graph(*graph(elements), candidates)


def project_on_graph(coords, edges, candidates, *, parallel_slack_m=None):
    # Insert each projection between the two actual nodes of its track segment.
    # Crossings and parallel tracks keep the original OSM connectivity.
    to_xy = Transformer.from_crs(4326, 32652, always_xy=True)
    to_ll = Transformer.from_crs(32652, 4326, always_xy=True)
    xy = {n: to_xy.transform(*p) for n, p in coords.items()}
    segments = [(LineString((xy[a], xy[b])), a, b) for a in edges for b in edges[a] if a < b]
    tree = STRtree([s[0] for s in segments])
    cuts, gaps, nodes = defaultdict(list), {}, {}
    next_id = -1
    for key, c in candidates.items():
        if not segments:
            gaps[key] = float("inf")
            continue
        pt = Point(*to_xy.transform(c["lon"], c["lat"]))
        nearest = int(tree.nearest(pt))
        gap = segments[nearest][0].distance(pt)
        gaps[key] = gap
        if gap <= SNAP_M and c["kind"] in RAIL:
            radius = min(SNAP_M, gap + (parallel_slack_m or 0))
            indices = tree.query(pt.buffer(radius + 0.001).envelope) if parallel_slack_m is not None else [nearest]
            for index in indices:
                line, a, b = segments[index]
                offset = line.distance(pt)
                if offset <= radius + 1e-8:
                    cuts[a, b].append((line.project(pt, normalized=True), key, offset))
    for (a, b), entries in cuts.items():
        length, way = edges[a].pop(b)
        del edges[b][a]
        fractions = {0.0: a, 1.0: b}
        for f, key, offset in sorted(entries):
            if f not in fractions:
                fractions[f] = next_id
                x = xy[a][0] + f * (xy[b][0] - xy[a][0])
                y = xy[a][1] + f * (xy[b][1] - xy[a][1])
                coords[next_id] = to_ll.transform(x, y)
                next_id -= 1
            if parallel_slack_m is None:
                nodes[key] = fractions[f]
            else:
                nodes.setdefault(key, {})[fractions[f]] = offset
        for (f, u), (h, v) in pairwise(sorted(fractions.items())):
            edges[u][v] = edges[v][u] = (length * (h-f), way)
    return coords, edges, gaps, nodes


def check_routes(stations, candidates, elements):
    coords, edges, gaps, nodes = snap_to_track(elements, candidates)

    @cache
    def path_between(a, b):
        return route([(nodes[a], 0)], [(nodes[b], 0)], edges)

    choices = [[c["id"] for c in s["candidates"] if c["id"] in nodes] for s in stations]
    intervals = [1000 * s["interval_km"] for s in stations[1:]]
    chains = []
    for first, middle, last in product(*choices):
        through = path_between(first, last)
        if nodes[middle] not in through or len({nodes[first], nodes[middle], nodes[last]}) != 3:
            continue
        # Measure both portions of the same end-to-end path, in historical order.
        cut = through.index(nodes[middle])
        paths = (through[:cut+1], through[cut:])
        parts = []
        for path, historical in zip(paths, intervals, strict=True):
            links = [edges[u][v] for u, v in pairwise(path)]
            length = sum(v for v, _ in links)
            if abs(length - historical) > min(MAX_ERROR_M, historical * MAX_ERROR_RATIO):
                break
            parts.append(dict(historical_km=historical/1000, modern_track_km=round(length/1000, 6),
                              difference_m=round(length-historical, 1), ways=list(dict.fromkeys(w for _, w in links)),
                              coords=[coords[n] for n in path]))
        if len(parts) == len(intervals):
            chains.append(dict(ids=(first, middle, last), parts=parts))
    return gaps, chains


def model_ranks(key, digest, stations, output_dir=OUT):
    model = json.loads((output_dir / f"{key}.json").read_text())
    if model["inputs_sha256"] != digest:
        raise ValueError(f"Run {key} again on the current input file")
    ranks = {}
    for s in stations:
        records = model["rankings"][s["id"]]
        if {r["id"] for r in records} != {c["id"] for c in s["candidates"]} or len(records) != len(s["candidates"]):
            raise ValueError(f"Incomplete {key} ranking for {s['id']}")
        ranks[s["id"]] = {r["id"]: (i, r["score"]) for i, r in enumerate(records, start=1)}
    return ranks


def main():
    raw = (OUT / "inputs.json").read_bytes()
    data = json.loads(raw)
    stations = data["stations"]
    digest = hashlib.sha256(raw).hexdigest()
    mgeo, qwen = (model_ranks(k, digest, stations) for k in ("mgeo", "qwen"))
    candidates = {c["id"]: c for s in stations for c in s["candidates"]}
    geometry_file = ROOT / "data/raw/overpass_railways.json"
    source = json.loads(geometry_file.with_suffix(".source.json").read_text())
    geom_raw = geometry_file.read_bytes()
    if hashlib.sha256(geom_raw).hexdigest() != source["sha256"]:
        raise ValueError("The rail geometry differs from its snapshot manifest")
    gaps, chains = check_routes(stations, candidates, json.loads(geom_raw)["elements"])
    summary, scores, features = [], [], []
    for i, s in enumerate(stations):
        row_id, pool = s["id"], s["candidates"]
        fits = {chain["ids"][i] for chain in chains}
        selected = candidates[next(iter(fits))] if len(fits) == 1 else None
        for c in pool:
            key = c["id"]
            if c["kind"] not in RAIL:
                reason = "地名或居民地线索"
            elif gaps[key] > SNAP_M:
                reason = "离所查滨绥线轨道超过200米"
            elif key in fits:
                reason = "同一条连通铁路上，两段站序、里程均相符"
            else:
                reason = "未找到同时符合站序与里程的路径"
            mr, ms = mgeo[row_id][key]
            qr, qs = qwen[row_id][key]
            scores.append(dict(史料站名=s["name"], 候选=c["name"], 候选类型=c["feature"], 来源=c["source"],
                               候选编号=key, 经度=c["lon"], 纬度=c["lat"], MGeo排名=mr, MGeo得分=ms,
                               Qwen排名=qr, Qwen得分=qs, 离现轨米=round(gaps[key], 1), GIS核查=reason, 来源链接=c["url"]))
        names = {c["id"]: c["name"] for c in pool}
        exact = [c["id"] for c in pool if c["name"].removesuffix("站") == s["name"].removesuffix("站")]
        model_tops = [names[min(r[row_id], key=lambda k: r[row_id][k][0])] if pool else "" for r in (mgeo, qwen)]
        if selected and len(pool) == 1:
            why = "仅一个候选，模型无法比较；地物类型、站序和两段里程支持优先核查"
        elif selected and all(top == selected["name"] for top in model_tops):
            why = "两个模型均排第一，车站类型、站序和两段里程相符"
        elif selected:
            why = "空间条件支持一个候选，模型排名需另核"
        else:
            why = "需补充证据区分候选" if fits else "缺少可贯通且里程相符的车站组合"
        note = "候选站址，1985年站中心待核" if selected else "待核"
        part = chains[0]["parts"][i-1] if len(chains) == 1 and i else {}
        summary.append(dict(史料站名=s["name"], 曾用名=s["alias"], 省志里程公里=s["km"], 原表位置=s["source_cell"],
                            省志出处=f"第{s['page']}页 表{s['table']}", 候选数=len(pool), MGeo首选=model_tops[0],
                            Qwen首选=model_tops[1], 仅按显示名称完全匹配="、".join(exact),
                            优先核查地点=selected["name"] if selected else "",
                            候选类型=selected["feature"] if selected else "", 候选编号=selected["id"] if selected else "",
                            经度=selected["lon"] if selected else "", 纬度=selected["lat"] if selected else "",
                            上一区间史料公里=s["interval_km"], 上一区间现代轨道公里=part.get("modern_track_km"),
                            沿轨减史料米=part.get("difference_m"), 判断依据=why, 状态=note,
                            对比表1993年自亚布力公里=s["km_1993_from_yabuli"], 对比表位置=s["comparison_cell"],
                            候选来源=selected["url"] if selected else ""))
        if selected:
            features.append(dict(type="Feature", geometry=dict(type="Point", coordinates=[selected["lon"], selected["lat"]]),
                                 properties=dict(name=s["name"], status=note, evidence=why, id=selected["id"],
                                                 source=selected["url"], feature=selected["feature"], km_1985=s["km"],
                                                 alias=s["alias"], candidate_count=len(pool))))
    if len(chains) == 1:
        for (a, b), part in zip(pairwise(stations), chains[0]["parts"], strict=True):
            features.append(dict(type="Feature", geometry=dict(type="LineString", coordinates=part["coords"]),
                                 properties=dict(name=f"{a['name']}—{b['name']}", status="沿现代铁轨推测的1985年走向",
                                                 **{k: v for k, v in part.items() if k != "coords"})))
    write_csv(OUT / "站址核查结果.csv", summary, list(summary[0]))
    write_csv(OUT / "候选地点评分.csv", scores, ["史料站名", "候选", "候选类型", "来源", "候选编号", "经度", "纬度",
              "MGeo排名", "MGeo得分", "Qwen排名", "Qwen得分", "离现轨米", "GIS核查", "来源链接"])
    save(OUT / "开道线前三站.geojson", dict(type="FeatureCollection", features=features,
         geometry_source=f"© OpenStreetMap contributors, {source['osm_timestamp']}, ODbL 1.0",
         place_source_time=data["osm_timestamp"], historical_source=data["source_book"], compatible_chains=len(chains)))
    for row in summary:
        print(row["史料站名"], row["优先核查地点"], row["上一区间现代轨道公里"], row["判断依据"])


if __name__ == "__main__":
    main()
