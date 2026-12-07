"""Run the local MGeo text ranker on fixed Binsui station choices.

From the project directory: tmp/mgeo-venv/bin/python scripts/run_mgeo_pilot.py
Inputs are the gazetteer transcription, the existing OSM snapshot and the official
iic/mgeo_geographic_textual_similarity_rerank_chinese_base files in data/raw/mgeo.
"""

import csv
import hashlib
import json
import math
import os
from importlib.metadata import version
from pathlib import Path

from build_working_map import ROOT, load_stations, match_candidates

MODEL = "iic/mgeo_geographic_textual_similarity_rerank_chinese_base"
MODEL_DIR = ROOT / "data/raw/mgeo"
WEIGHT_SHA256 = "d9ee7260bd1da000b280fdc08fb4f2ea77b7c6690234a60aaeb3faf58f517fc9"
RESULT = ROOT / "outputs/mgeo_pilot.json"


def load_ranker():
    cache = ROOT / "tmp/mgeo-cache"
    os.environ.setdefault("MODELSCOPE_CACHE", str(cache))
    os.environ.setdefault("HF_HOME", str(cache / "hf"))
    os.environ.setdefault("MPLCONFIGDIR", str(cache / "mpl"))
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    with (MODEL_DIR / "pytorch_model.bin").open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != WEIGHT_SHA256:
            raise ValueError("The checkpoint differs from the official ModelScope file.")

    import torch
    from modelscope.pipelines.multi_modal.mgeo_ranking_pipeline import MGeoRankingPipeline

    torch.set_num_threads(4)
    return MGeoRankingPipeline(model=str(MODEL_DIR), device="cpu")


def evaluate(ranker, row, candidates, selection, condition, *, alias="", types=None):
    query = f"滨绥铁路{row['name']}站"
    if alias:
        query += f"，曾用名{alias}"
    exact = match_candidates(row["name"], alias, candidates)
    result = {
        "row": row["record_id"], "station": row["name"], "condition": condition,
        "printed_page": row["source_print_page"], "table": row["source_table"],
        "query": query, "candidate_selection": selection,
        "rule_matches": [c["candidate_id"] for c in exact],
        "ranking": [],
    }
    if not candidates:
        result["status"] = "no_candidates"
        return result

    texts = [c["name"] for c in candidates]
    if types:
        texts = [f"{c['name']}，{types[c['candidate_id']]}" for c in candidates]
    scores = ranker({"source_sentence": [query], "sentences_to_compare": texts})["scores"]
    if len(scores) != len(texts) or not all(math.isfinite(s) for s in scores):
        raise ValueError("MGeo returned invalid scores.")
    items = [
        {"input_index": i, "id": c["candidate_id"], "name": c["name"],
         "text": text, "score": score}
        for i, (c, text, score) in enumerate(zip(candidates, texts, scores), start=1)
    ]
    result["ranking"] = sorted(items, key=lambda item: item["score"], reverse=True)
    result["status"] = "scored"
    return result


def main():
    rows = {r["record_id"]: r for r in load_stations()}
    with (ROOT / "data/processed/osm_station_inventory.csv").open(encoding="utf-8-sig") as f:
        inventory = list(csv.DictReader(f))
    snapshot = json.loads((ROOT / "data/raw/overpass_railways.json").read_text())
    provenance = json.loads((ROOT / "data/raw/overpass_railways.source.json").read_text())
    harbin = match_candidates(rows["M01"]["name"], "", inventory)
    harbin_ids = {c["candidate_id"] for c in harbin}
    types = {}
    for e in snapshot["elements"]:
        osm_id = f"{e['type']}:{e['id']}"
        if osm_id in harbin_ids:
            tags = e["tags"]
            if tags.get("subway") == "yes":
                types[osm_id] = "地铁车站"
            elif tags.get("train") == "yes":
                types[osm_id] = "铁路火车站"

    yabuli = [c for c in inventory if rows["M26"]["name"] in c["name"]]
    qifeng = []
    for record_id in ("M34", "M35", "M36"):
        row = rows[record_id]
        qifeng.extend(match_candidates(row["name"], row["aliases"], inventory))
    zhishan = match_candidates(rows["M30"]["name"], rows["M30"]["aliases"], inventory)

    ranker = load_ranker()
    original = "原站名和别名在当前快照中的全部匹配"
    neighbors = "奇峰及其前后站山市、敖头的实际 OSM 地点；两座邻站作为对照"
    trials = [
        evaluate(ranker, rows["M01"], harbin, original, "只给候选站名"),
        evaluate(ranker, rows["M01"], harbin, original, "补充 OSM 车站类型", types=types),
        evaluate(ranker, rows["M26"], yabuli, "快照中名称含亚布力的全部车站", "比较近名车站"),
        evaluate(ranker, rows["M35"], qifeng, neighbors, "查询只含奇峰"),
        evaluate(ranker, rows["M35"], qifeng, neighbors, "补充志书别名", alias=rows["M35"]["aliases"]),
        evaluate(ranker, rows["M30"], zhishan, original, "检查是否有候选", alias=rows["M30"]["aliases"]),
    ]
    output = {
        "model": MODEL, "weights_sha256": WEIGHT_SHA256, "device": "cpu",
        "mode": "ModelScope text-only query–POI ranking",
        "packages": {p: version(p) for p in ("modelscope", "torch", "transformers", "datasets", "huggingface-hub")},
        "osm_snapshot": provenance["osm_timestamp"], "osm_sha256": provenance["sha256"],
        "attribution": provenance["attribution"], "trials": trials,
    }
    RESULT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for t in trials:
        scores = ", ".join(f"{c['name']} {c['score']:.4f}" for c in t["ranking"])
        print(f"{t['station']} | {t['condition']} | {scores or '无候选'}")


if __name__ == "__main__":
    main()
