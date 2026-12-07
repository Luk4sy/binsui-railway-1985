"""Verify both 1985 tables against the original workbook; assemble full-line model inputs."""
import hashlib
import json
from collections import defaultdict
from functools import cache

from opencc import OpenCC
from openpyxl import load_workbook
from pypinyin import lazy_pinyin

from build_working_map import BBOX, ROOT, load_stations
from fetch_binsui_places import FULL_OUT, FULL_RAW, terms
from prepare_kaidao_candidates import (COMPARISON, MCGD_URL, SOURCE_BOOK, mcgd_candidates, mcgd_places,
                                       osm_candidates, save, spelling, tgaz_candidates)

SIMPLIFIED = OpenCC("t2s")


@cache
def normalize(s):
    return spelling(SIMPLIFIED.convert(s))


def read_history():
    primary = load_workbook(ROOT / SOURCE_BOOK, read_only=True, data_only=True)
    comparison = load_workbook(ROOT / COMPARISON, read_only=True, data_only=True)
    try:
        sheet = list(primary["滨绥线"].values)
        transcripts = {t: list(comparison[f"1985表{t}原文"].values) for t in ("2-3", "2-4")}
        later = defaultdict(list)
        for table in ("2-1-3", "2-1-4"):
            for number, row in enumerate(comparison[f"1993表{table}原文"].values, 1):
                if isinstance(row[0], int):
                    later[row[1]].append(dict(table=table, grade=row[3], km=row[4], alias=row[2],
                                              cell=f"1993表{table}原文!A{number}:F{number}"))
        verified = []
        for r in load_stations():
            main = r["route"] == "main"
            num = r["order"] + (2 if main else 61)
            name, alias, grade, km, interval = sheet[num-1]
            src = name, alias or "", float(km), interval or None
            other = transcripts[r["source_table"]][r["order"]+2]
            if src != (r["name"], r["aliases"], r["chainage_km"], r["interval_km"]) or (
                src != (other[1], other[2] or "", float(other[4]), other[5] or None)):
                raise ValueError(f"Source disagreement at 滨绥线!A{num}:E{num}")
            origin = "哈尔滨" if main else "亚布力"
            title = "主线" if main else "开道绕行线"
            alias_text = f"，曾用名{alias}" if alias else ""
            query = f"1985年黑龙江滨绥铁路{title}的{name}站{alias_text}，从{origin}起算的里程是{km:g}公里。"
            verified.append(dict(id=r["record_id"], route=r["route"], order=r["order"], name=name, alias=alias or "",
                                 km=float(km), interval_km=interval or None, grade=grade or other[3], query=query,
                                 terms=terms(r), source_cell=f"滨绥线!A{num}:E{num}", row=num, table=r["source_table"],
                                 page=r["source_print_page"], later=later.get(name, [])))
        return verified
    finally:
        primary.close()
        comparison.close()


def main():
    stations = read_history()
    osm_path = FULL_RAW / "osm_places.json"
    osm_meta = json.loads(osm_path.with_suffix(".source.json").read_text())
    raw = osm_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != osm_meta["sha256"]:
        raise ValueError("OSM place input differs from the saved snapshot")
    elements = json.loads(raw)["elements"]
    mcgd = mcgd_places(BBOX)
    tgaz = json.loads((FULL_RAW / "tgaz_queries.json").read_text())
    lookup = {r["name"]: r for r in tgaz["queries"]}
    for s in stations:
        names = {normalize(n) for n in (s["name"], s["alias"]) if n}
        roman = {"".join(lazy_pinyin(n)) for n in names}
        # Common official railway spellings in the project's OSM snapshot.
        roman.update({"哈尔滨": ["harbin"], "穆棱": ["muling"]}.get(s["name"], []))
        osm = osm_candidates(names, elements, BBOX, normalize)
        places = mcgd_candidates(names | roman, mcgd, normalize)
        historic, s["tgaz_queries"] = tgaz_candidates(s["terms"], lookup, BBOX)
        s["candidates"] = sorted(osm + places + historic, key=lambda c: c["id"])
    FULL_OUT.mkdir(parents=True, exist_ok=True)
    save(FULL_OUT / "inputs.json", dict(source_workbook=SOURCE_BOOK, comparison_workbook=COMPARISON,
         source_book="《黑龙江省志·铁路志》表2-3、2-4，第77–79页", bbox_wsen=BBOX, mcgd_release=MCGD_URL,
         osm_timestamp=osm_meta["osm_timestamp"], tgaz_retrieved=tgaz["retrieved_utc"], stations=stations))
    print("Station records", len(stations), "candidate pairs", sum(len(s["candidates"]) for s in stations))


if __name__ == "__main__":
    main()
