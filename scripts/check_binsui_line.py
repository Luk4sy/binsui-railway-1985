"""Publish a decision for every 1985 station row and every consecutive interval."""
import hashlib
import json
from collections import Counter, defaultdict
from itertools import pairwise

from binsui_track_matching import (NETWORK_NAMES, PARALLEL_M, RailNetwork, active_binsui, build_sections,
                                   choose_runs, old_east, old_gaoling, reconcile_sites, usable_station)
from build_working_map import ROOT, write_csv
from check_kaidao_tracks import model_ranks
from fetch_binsui_places import FULL_OUT, FULL_RAW
from infer_1985 import MAX_ERROR_M, MAX_ERROR_RATIO, SNAP_M, distance
from prepare_kaidao_candidates import save

DUTUNNELS = {181492133, 554597913}
SITESTATUS = {"supported": "有区间里程支持", "clue": "车站线索，区间待核", "multiple": "多个站址待分辨",
              "place_only": "仅有地名线索", "missing": "无候选", "conflict": "相邻区段的站址证据冲突"}
TIERS = {"ordered": "连续站序和里程相符", "pair": "仅两站里程相符", "unresolved": "待核"}


def csv_file(name, rows):
    write_csv(FULL_OUT / name, rows, list(rows[0]))


def verified_segments(stations, nets):
    sections = build_sections(stations, nets)
    for seg in sections:
        if seg.a["id"] == "D07" and seg.choices:
            # Both bores are documented. A model or a short path cannot date an individual bore.
            without_bore = [c for c in seg.choices if not any(
                seg.net.edges[u][v][1] in DUTUNNELS for u, v in pairwise(c.path))]
            if len(without_bore) != len(seg.choices):
                seg.reason = "端点与里程相符，杜草双隧道的1985年具体线位待核（省志第74–75页）"
                seg.choices = []
    common = reconcile_sites(sections)
    choose_runs(sections)
    return sections, common


def section_feature(seg, timestamp):
    opt, net = seg.selected, seg.net
    source = f"《黑龙江省志·铁路志》表{seg.b['table']}，印刷第{seg.b['page']}页"
    p = dict(start=seg.a["id"], end=seg.b["id"], names=seg.a["name"]+"—"+seg.b["name"],
             route=seg.a["route"], historical_km=seg.km, status="inferred" if opt else "unresolved",
             tier=seg.tier, tier_label=TIERS[seg.tier], network=net.name, network_label=NETWORK_NAMES[net.name],
             source=source, source_cells=[seg.a["source_cell"], seg.b["source_cell"]], reason=seg.reason,
             osm_timestamp=timestamp, shortest_tested_km=round(min(m[2] for m in seg.measured)/1000, 3) if seg.measured else None)
    if not opt:
        return dict(type="Feature", properties=p, geometry=None)
    ids = list(dict.fromkeys(net.edges[u][v][1] for u, v in pairwise(opt.path)))
    p.update(track_km=round(opt.length/1000, 6), delta_m=round(opt.length - seg.km*1000, 1),
             difference_m=round(abs(opt.length - seg.km*1000), 1), osm_ways=ids, start_candidate=opt.a, end_candidate=opt.b)
    return dict(type="Feature", properties=p,
                geometry=dict(type="LineString", coordinates=[net.coords[i] for i in opt.path]))


def related_buildings(candidate, landmarks):
    found = []
    for obj in landmarks:
        if obj["tags"]["name"].removesuffix("站") != candidate["name"].removesuffix("站"):
            continue
        pt = obj.get("center", obj)
        offset = distance((candidate["lon"], candidate["lat"]), (pt["lon"], pt["lat"]))
        if offset <= SNAP_M:
            found.append(dict(name=obj["tags"]["name"], m=round(offset), url=f"https://www.openstreetmap.org/{obj['type']}/{obj['id']}"))
    return found


def station_outputs(stations, segs, common, ranks, nets, landmarks):
    selected = defaultdict(set)
    relevant = defaultdict(set)
    for seg in segs:
        for s in (seg.a, seg.b):
            relevant[s["id"]].add(seg.net.name)
        if seg.selected:
            selected[seg.a["name"]].add(seg.selected.a)
            selected[seg.b["name"]].add(seg.selected.b)
    reviews, csv_station, csv_scores, points = {}, [], [], []
    for s in stations:
        row_id, name, pool = s["id"], s["name"], s["candidates"]
        by_id = {c["id"]: c for c in pool}
        rail = [c for c in pool if usable_station(c)]
        chosen, site_ids = None, selected[name]
        assert len(site_ids) <= 1, f"Inconsistent historical site for {name}"
        if site_ids:
            chosen, status = by_id[next(iter(site_ids))], "supported"
        elif name in common and not common[name]:
            status = "conflict"
        elif len(rail) == 1:
            chosen, status = rail[0], "clue"
        else:
            status = "multiple" if rail else ("place_only" if pool else "missing")
        tops = [min(m[row_id], key=lambda key: m[row_id][key][0]) if pool else None for m in ranks]
        exact = [c["id"] for c in pool if c["name"].removesuffix("站") == name.removesuffix("站")]
        by_network = sorted(relevant[row_id])
        note = {"虎峰": "分局志第837页记载1990年站场西移60米。", "治山": "分局志第837页记载1990年新建站舍，原站中心仍待核。",
                "杜草": "分局志第837页记载车站在杜草隧道北出口附近。"}.get(name, "")
        names = []
        for c in pool:
            key = c["id"]
            where = ", ".join(f"{NETWORK_NAMES[n]} {round(nets[n].gaps[key])} m" for n in by_network)
            marks = related_buildings(c, landmarks) if usable_station(c) else []
            evidence = "、".join(f"{m['name']}（约{m['m']}米）" for m in marks)
            names.append(dict(id=key, name=c["name"], feature=c["feature"], source=c["source"], url=c["url"],
                              lat=c["lat"], lon=c["lon"], mgeo=ranks[0][row_id][key][0],
                              qwen=ranks[1][row_id][key][0], buildings=marks))
            mr, ms = ranks[0][row_id][key]
            qr, qs = ranks[1][row_id][key]
            csv_scores.append(dict(记录=row_id, 史料站名=name, 候选名称=c["name"], 候选编号=key, 类型=c["feature"],
                                   来源=c["source"], 经度=c["lon"], 纬度=c["lat"], MGeo名次=mr, MGeo得分=ms,
                                   Qwen名次=qr, Qwen得分=qs, 到相应轨道的距离=where, 邻近站房=evidence,
                                   站房来源=" ".join(m["url"] for m in marks), 来源链接=c["url"]))
        hint = chosen["id"] if chosen else None
        old_sites = [c["id"] for c in names if c["buildings"]]
        if status == "supported":
            if len(pool) == 1:
                why = "只有一个候选，区间里程提供空间依据"
            elif tops == [hint, hint]:
                why = "两个模型的首选与区间核查一致"
            else:
                why = "以相邻车站和沿轨里程筛选，模型排名另列"
        elif status == "clue":
            why = "有一个铁路车站候选，尚缺可核对的区间"
        elif status == "multiple" and len(old_sites) == 1:
            hint = old_sites[0]
            why = "优先核查标为老站的地点，附近另有同名老站房，1985年站中心待查"
        elif status == "multiple" and tops[0] == tops[1] and tops[0] in {c["id"] for c in rail}:
            hint = tops[0]
            why = "两模型首选相同，可优先查证，尚缺区间支持"
        else:
            why = SITESTATUS[status]
        review = dict(status=status, label=SITESTATUS[status], chosen=chosen["id"] if chosen else None,
                      priority=hint, basis=why, mgeo=tops[0], qwen=tops[1], candidates=names, note=note)
        reviews[row_id] = review
        csv_station.append(dict(记录=row_id, 线路="主线" if s["route"]=="main" else "开道绕行线", 顺序=s["order"],
                                站名=name, 曾用名=s["alias"], 省志里程公里=s["km"], 站间里程公里=s["interval_km"],
                                候选数=len(pool), 可作站址的铁路候选数=len(rail), 判定=SITESTATUS[status],
                                优先核查地点=by_id[hint]["name"] if hint else "", 优先核查编号=hint, 推荐依据=why,
                                优先核查经度=by_id[hint]["lon"] if hint else None, 优先核查纬度=by_id[hint]["lat"] if hint else None,
                                地图候选点编号=review["chosen"],
                                地图候选点经度=chosen["lon"] if chosen else None, 地图候选点纬度=chosen["lat"] if chosen else None,
                                MGeo首选编号=tops[0], Qwen首选编号=tops[1],
                                MGeo首选=by_id[tops[0]]["name"] if pool else "", Qwen首选=by_id[tops[1]]["name"] if pool else "",
                                原名完全相同="、".join(exact), 依据来源=by_id[hint]["url"] if hint else "",
                                原Excel位置=s["source_cell"], 省志表号=s["table"], 印刷页=s["page"], 史料备注=note))
        if chosen:
            points.append(dict(type="Feature", geometry=dict(type="Point", coordinates=[chosen["lon"],chosen["lat"]]),
                               properties=dict(record=row_id, name=name, km_1985=s["km"], status=SITESTATUS[status],
                                               id=chosen["id"], source=chosen["url"], historical_status="1985年站中心待核")))
    return reviews, csv_station, csv_scores, points


def main():
    raw = (FULL_OUT/"inputs.json").read_bytes()
    data = json.loads(raw)
    stations = data["stations"]
    ranks = [model_ranks(k, hashlib.sha256(raw).hexdigest(), stations, FULL_OUT) for k in ("mgeo","qwen")]
    candidates = {c["id"]:c for s in stations for c in s["candidates"]}
    tracks = json.loads((FULL_RAW/"track_ways.json").read_text())
    ways, stamp = tracks["elements"], tracks["timestamp"]
    area_query = json.loads((FULL_RAW/"gaolingzi_rails.json").read_text())["elements"]
    pbf_branch = {w["id"]:w for w in ways if old_gaoling(w["tags"])}
    branch_check = {str(w["id"]): w["id"] in pbf_branch and w["geometry"]==pbf_branch[w["id"]]["geometry"]
                    for w in area_query if old_gaoling(w["tags"])}
    nets = {k:RailNetwork(k, ways, candidates, f) for k, f in
            (("modern", active_binsui), ("gaoling", old_gaoling), ("east", old_east))}
    segs, common = verified_segments(stations, nets)
    features = [section_feature(s, stamp) for s in segs]
    landmarks = json.loads((FULL_RAW/"station_landmarks.json").read_text())["elements"]
    reviews, rows, scores, points = station_outputs(stations, segs, common, ranks, nets, landmarks)
    segment_rows, summary = [], {}
    for f in features:
        z = f["properties"]
        segment_rows.append(dict(起站编号=z["start"], 终站编号=z["end"], 区段=z["names"], 判定=z["tier_label"],
                                 核查轨道=z["network_label"], 史料公里=z["historical_km"], 通过核查的沿轨公里=z.get("track_km"),
                                 沿轨减史料米=z.get("delta_m"), 可达走法最短公里=z["shortest_tested_km"],
                                 判断依据=z["reason"], 史料出处=z["source"], 原表位置="、".join(z["source_cells"]),
                                 轨道编号=" ".join(map(str,z.get("osm_ways", []))), OSM时点=stamp))
    for group in ("main","kaidao"):
        rr = [s for s in stations if s["route"] == group]
        seg = [x["properties"] for x in features if x["properties"]["route"]==group]
        drawn = [x for x in seg if x["status"]=="inferred"]
        summary[group] = dict(records=len(rr), intervals=len(seg), historical_km=rr[-1]["km"]-rr[0]["km"],
                              drawn=len(drawn), drawn_historical_km=round(sum(x["historical_km"] for x in drawn),1),
                              tiers=dict(Counter(x["tier"] for x in seg)))
    baseline = dict(pairs=len(scores), no_candidates=sum(not s["candidates"] for s in stations),
                    multiple_candidates=sum(len(s["candidates"])>1 for s in stations),
                    model_disagreements=sum(v["mgeo"]!=v["qwen"] for v in reviews.values()),
                    distinct_ids=len(candidates), different_station_names=len({s["name"] for s in stations}))
    audit = dict(summary=summary, ranking=baseline, reviews=reviews, osm_geometry_timestamp=stamp, pbf_sha256=tracks["pbf_sha256"],
                 gaoling_osm_api_geometry_agrees_with_snapshot=branch_check,
                 reference_ways={"gaoling":[w["id"] for w in ways if old_gaoling(w["tags"])],
                                 "east":[w["id"] for w in ways if old_east(w["tags"])]},
                 settings=dict(snap_m=SNAP_M, parallel_track_slack_m=PARALLEL_M, maximum_difference_m=MAX_ERROR_M,
                               maximum_relative_difference=MAX_ERROR_RATIO), site_status=dict(Counter(v["status"] for v in reviews.values())))
    csv_file("全线站址核查.csv", rows)
    csv_file("全线候选评分.csv", scores)
    csv_file("全线区段核查.csv", segment_rows)
    collection = dict(type="FeatureCollection", features=features, source="© OpenStreetMap contributors / Geofabrik, ODbL",
                      geometry_timestamp=stamp, dossier="《黑龙江省志·铁路志》表2-3、2-4")
    save(ROOT/"outputs/1985区段推断.geojson", collection)
    save(FULL_OUT/"全线候选站址.geojson", dict(type="FeatureCollection", features=points, source=collection["source"]))
    save(FULL_OUT/"核查摘要.json", audit)
    print(json.dumps({"routes":summary,"scores":baseline,"station_status":audit["site_status"]},ensure_ascii=False))


if __name__ == "__main__":
    main()
