"""Test whether committing to the models' station choices recovers missing 1985 intervals."""
import argparse
import hashlib
import json
from pathlib import Path

from binsui_track_matching import RailNetwork, active_binsui, build_sections, old_east, old_gaoling, usable_station
from build_working_map import ROOT, write_csv
from check_binsui_line import TIERS, section_feature, verified_segments
from check_kaidao_tracks import model_ranks
from fetch_binsui_places import FULL_OUT, FULL_RAW

POLICIES = {
    "all": "GIS 检查全部合格候选",
    "mgeo": "只用 MGeo 首选",
    "qwen": "只用 Qwen 首选",
    "agree": "只用两模型一致的首选",
    "two": "两模型各留前两名，交给 GIS",
}
DETAIL_FILE = "待核区段模型选址对照.csv"
REPORT_FILE = "待核区段模型选址实验.md"


def leading(candidates, scores, limit):
    """Rank eligible railway sites. Abstain on a top-one tie, retain ties at the top-two cutoff."""
    ordered = sorted(candidates, key=lambda c: scores[c["id"]][1], reverse=True)
    if len(ordered) <= limit:
        return ordered
    cutoff = scores[ordered[limit - 1]["id"]][1]
    if limit == 1 and scores[ordered[1]["id"]][1] == cutoff:
        return []
    return [c for c in ordered if scores[c["id"]][1] >= cutoff]


def station_choices(station, mgeo, qwen):
    eligible = [c for c in station["candidates"] if usable_station(c)]
    first_m, first_q = (leading(eligible, ranks, 1) for ranks in (mgeo, qwen))
    top_two = {c["id"] for ranks in (mgeo, qwen) for c in leading(eligible, ranks, 2)}
    return {"all": eligible, "mgeo": first_m, "qwen": first_q,
            "agree": first_m if first_m == first_q else [], "two": [c for c in eligible if c["id"] in top_two]}


def interval(seg):
    return seg.a["id"], seg.b["id"]


def route_name(seg):
    return seg.a["name"] + "—" + seg.b["name"]


def evaluate(ranking_dir):
    raw = (FULL_OUT / "inputs.json").read_bytes()
    stations = json.loads(raw)["stations"]
    digest = hashlib.sha256(raw).hexdigest()
    mgeo, qwen = (model_ranks(model, digest, stations, ranking_dir) for model in ("mgeo", "qwen"))
    picks = {s["id"]: station_choices(s, mgeo[s["id"]], qwen[s["id"]]) for s in stations}
    track = json.loads((FULL_RAW / "track_ways.json").read_text())
    places = {c["id"]: c for s in stations for c in s["candidates"]}
    nets = {name: RailNetwork(name, track["elements"], places, include) for name, include in
            (("modern", active_binsui), ("gaoling", old_gaoling), ("east", old_east))}
    # The graph and its projection points are identical in every arm. Only the allowed site IDs change.
    runs = {}
    for policy in POLICIES:
        restricted = [dict(s, candidates=picks[s["id"]][policy]) for s in stations]
        sections, _ = verified_segments(restricted, nets)
        runs[policy] = {interval(seg): seg for seg in sections}
    base = runs["all"]
    published = json.loads((ROOT / "outputs/1985区段推断.geojson").read_text())["features"]
    rebuilt = [section_feature(seg, track["timestamp"]) for seg in base.values()]
    if json.loads(json.dumps(rebuilt)) != published:
        raise ValueError("The no-model control differs from the published map. Check the input snapshot.")
    missing = [key for key, seg in base.items() if not seg.selected]
    drawn = {key for key, seg in base.items() if seg.selected}
    # Inspect the distance test before reconciling adjacent stations or applying the tunnel evidence.
    spatial_pairs = {interval(seg): {(c.a, c.b) for c in seg.choices} for seg in build_sections(stations, nets)}
    rows = []
    for key in missing:
        seg = base[key]
        agreed = runs["agree"][key]
        closest = min((m[2] / 1000 for m in agreed.measured), key=lambda km: abs(km - seg.km), default=None)
        row = {"区段": route_name(seg), "线路": "主线" if seg.a["route"] == "main" else "开道绕行线",
               "史料公里": seg.km, "起站合格候选数": len(picks[key[0]]["all"]), "终站合格候选数": len(picks[key[1]]["all"])}
        for policy, label in (("mgeo", "MGeo"), ("qwen", "Qwen")):
            ends = [picks[k][policy] for k in key]
            row[label + "选的两站"] = " → ".join(opt[0]["name"] if opt else "未选" for opt in ends)
            row[label + "核查结果"] = TIERS[runs[policy][key].tier]
            row[label + "候选编号"] = " → ".join(opt[0]["id"] if opt else "—" for opt in ends)
        row.update({"一致首选的核查依据": agreed.reason, "一致首选可测的最接近史料公里": round(closest, 4) if closest is not None else "",
                    "该走法减史料米": round((closest-seg.km)*1000, 1) if closest is not None else "",
                    "各模型保留前二后的依据": runs["two"][key].reason, "全部候选中通过轨道和里程的站址组合数": len(spatial_pairs[key]),
                    "无模型时的依据": seg.reason, "1985原表位置": "、".join([seg.a["source_cell"], seg.b["source_cell"]])})
        rows.append(row)

    lines = ["# 模型选站后，待核区段能补多少", "",
             f"对照起点是已发布地图的 {len(base)} 个区段，其中 {len(missing)} 段待核。两模型使用相同的史料和候选，先选站址，GIS 再检查。",
             "候选限于铁路车站或废站，并剔除有明确记录在 1985 年后启用的站。各组使用相同的轨道、接轨距离、里程容差、站序和双隧道年代证据。", "",
             "| 使用哪些站址 | 原待核段中新增 | 新增史料公里 | 原已绘段中失去 | 全线可画 |",
             "|---|---:|---:|---|---:|"]
    for policy, name in POLICIES.items():
        run = runs[policy]
        gained = [key for key in missing if run[key].selected]
        lost = [route_name(base[key]) for key in base if key in drawn and not run[key].selected]
        lines.append(f"| {name} | {len(gained)} | {sum(base[key].km for key in gained):.1f} | "
                     f"{'、'.join(lost) or '0'} | {sum(bool(seg.selected) for seg in run.values())} / {len(base)} |")
    passing = [route_name(base[key]) for key in missing if spatial_pairs[key]]
    lines.extend(["", f"原待核段中，遍历所有合格站址后，能找到连通且符合史料里程的共有 {len(passing)} 段"
                  + (f"（{'、'.join(passing)}）。" if passing else "。"), ""])
    for key in missing:
        if spatial_pairs[key]:
            lines.append(f"- {route_name(base[key])}。{base[key].reason}。")

    focus = {rid for key in missing for rid in key}
    anchors = {}
    for seg in base.values():
        if seg.selected:
            anchors[seg.a["id"]] = seg.selected.a
            anchors[seg.b["id"]] = seg.selected.b
    checks = [s for s in stations if s["id"] in focus and s["id"] in anchors and len(picks[s["id"]]["all"]) > 1]
    lines.extend(["", "## 多个站址中选了谁", "",
                  "下表只比较出现在待核段、同时又有已绘邻段支持、且至少有两个铁路候选的站表记录。邻段结果提供内部对照，1985 年站址仍须历史资料核实。", "",
                  "| 史料站名 | 合格铁路候选数 | MGeo 首选 | Qwen 首选 | 邻段里程支持 |",
                  "|---|---:|---|---|---|"])
    for s in checks:
        k = s["id"]
        names = [picks[k][policy][0]["name"] if picks[k][policy] else "未选" for policy in ("mgeo", "qwen")]
        lines.append(f"| {s['name']} | {len(picks[k]['all'])} | {names[0]} | {names[1]} | {places[anchors[k]]['name']} |")
    lines.extend(["", f"[逐段选址、里程和未通过原因]({DETAIL_FILE})。"])
    write_csv(FULL_OUT / DETAIL_FILE, rows, list(rows[0]) if rows else ["区段", "线路", "史料公里"])
    (FULL_OUT / REPORT_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ranking-dir", type=Path, default=FULL_OUT, help="Directory with the two hashed model outputs.")
    evaluate(parser.parse_args().ranking_dir)
