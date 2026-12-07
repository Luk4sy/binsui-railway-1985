"""Prepare identical, sourced inputs for the two station rankers on the first three stops."""
import csv
import hashlib
import json
import re
from collections import defaultdict

from build_working_map import ROOT, load_stations

RAW = ROOT / "data/raw/station_matching"
OUT = ROOT / "outputs/yabuli_zhishan/station_matching"
MCGD = "MCGD_Data2026_08_25.csv"
MCGD_URL = "https://doi.org/10.5281/zenodo.22094815"
SOURCE_BOOK = "黑龙江省志铁路志-滨绥滨洲长滨线车站分布表.xlsx"
COMPARISON = "史料摘录/2026-11-21/1985-1993滨绥线车站信息对比表.xlsx"
BBOX = (128.37, 44.72, 128.97, 45.05)
IDS = ("D01", "D02", "D03")
# Search spellings for the three historical names and their recorded aliases.
ROMAN = (("yabuli", "yabuluoni"), ("mingxintun", "changping"), ("yuchi",))
TGAZ_TERMS = (("亚布力", "亞布力", "亚布洛尼", "亞布洛尼"), ("明新屯", "明新", "昌平"), ("鱼池", "魚池"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def in_area(lon, lat, bounds=BBOX):
    west, south, east, north = bounds
    return west <= lon <= east and south <= lat <= north


def spelling(name):
    return re.sub(r"[\s'’.-]", "", name.casefold()).translate(str.maketrans("亞魚鎮鄉車", "亚鱼镇乡车"))


def historical_rows():
    from openpyxl import load_workbook

    source = {r["record_id"]: r for r in load_stations()}
    wb = load_workbook(ROOT / SOURCE_BOOK, read_only=True, data_only=True)
    comparison = load_workbook(ROOT / COMPARISON, read_only=True, data_only=True)
    results = []
    try:
        for i, record in enumerate(IDS):
            row = source[record]
            name, alias, _, km, interval = next(wb["滨绥线"].iter_rows(
                min_row=62+i, max_row=62+i, max_col=5, values_only=True))
            if (name, alias or "", float(km), interval or None) != (
                row["name"], row["aliases"], row["chainage_km"], row["interval_km"]):
                raise ValueError(f"Check source workbook row {62+i}")
            cross = next(comparison["开道线对比"].iter_rows(
                min_row=4+i, max_row=4+i, max_col=6, values_only=True))
            if cross[0] != name or cross[1] != km:
                raise ValueError(f"Check comparison workbook row {4+i}")
            results.append(dict(id=record, name=name, alias=alias or "", km=float(km),
                                interval_km=interval or None, source_cell=f"滨绥线!A{62+i}:E{62+i}",
                                page=row["source_print_page"], table=row["source_table"],
                                comparison_cell=f"开道线对比!A{4+i}:F{4+i}", km_1993_from_yabuli=cross[5]))
    finally:
        wb.close()
        comparison.close()
    return results


def osm_candidates(names, elements, bounds=BBOX, normalize=spelling):
    found = []
    for item in elements:
        tags = item["tags"]
        name = tags.get("name", "")
        aliases = [s.strip() for k in ("alt_name", "old_name", "short_name", "loc_name", "name:zh", "name:zh-Hans", "official_name")
                   for s in re.split(r"[;；]", tags.get(k, "")) if s.strip()]
        old = (tags.get("railway") in ("abandoned_station", "disused_station")
               or any(tags.get(k) in ("station", "halt") for k in
                      ("abandoned:railway", "disused:railway", "railway:historic", "demolished:railway")))
        rail = old or tags.get("railway") in ("station", "halt") or (
            tags.get("public_transport") == "station" and tags.get("train") == "yes")
        if not rail and not tags.get("place"):
            continue
        variants = {normalize(v) for v in (name, *aliases)}
        variants.update(v.removesuffix("火车站").removesuffix("站") for v in list(variants))
        suffixes = ("", "东", "西", "南", "北", "老站", "旧址", "站旧址") if rail else ("", "镇", "乡", "村", "屯", "朝鲜族乡")
        sought = {n+s for n in names for s in suffixes}
        if rail:
            sought.update(prefix+n for n in names for prefix in ("老", "旧"))
        if not variants.intersection(sought):
            continue
        kind = "former_station" if old else ("station" if rail else "settlement")
        if tags.get("station") in ("subway", "light_rail", "tram") or tags.get("subway") == "yes":
            kind = "urban_transit"
        feature = {"former_station": "废弃或停用车站", "station": "铁路车站", "settlement": "居民地",
                   "urban_transit": "城市轨道交通车站"}[kind]
        point = item.get("center", item)
        if not in_area(point["lon"], point["lat"], bounds):
            continue
        found.append(dict(id=f"osm:{item['type']}:{item['id']}", name=name, kind=kind, feature=feature,
                          lon=point["lon"], lat=point["lat"], source="OSM",
                          url=f"https://www.openstreetmap.org/{item['type']}/{item['id']}",
                          text=f"{name}，{feature}。", tags=tags))
    return found


def mcgd_places(bounds=BBOX):
    path = RAW / MCGD
    if hashlib.md5(path.read_bytes()).hexdigest() != "48b9c064c8e151169b76809d375d19b4":
        raise ValueError("Check the MCGD release against its Zenodo checksum")
    places = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                lon, lat = float(row["LONG"]), float(row["LAT"])
            except ValueError:
                continue
            if in_area(lon, lat, bounds):
                places[row["LocID"]].append(row)
    return places


def mcgd_candidates(names, places, normalize=spelling):
    found = []
    for loc_id, rows in places.items():
        matches = [r for r in rows if normalize(r["Name"]) in names]
        if not matches:
            continue
        row = matches[0]
        names_seen = [r["Name"] for r in rows]
        found.append(dict(id=f"mcgd:{loc_id}", name=row["Name"], kind="gazetteer", feature="地名记录",
                          lon=float(row["LONG"]), lat=float(row["LAT"]), source="MCGD", url=MCGD_URL,
                          text=f"{row['Name']}，黑龙江地名记录。收录写法有{'、'.join(names_seen[:12])}。",
                          spellings=names_seen, name_ids=[r["NameID"] for r in rows]))
    return found


def tgaz_candidates(terms, lookups, bounds=BBOX):
    found, audit = {}, {}
    for term in terms:
        data = lookups[term]["response"]
        rows = data["placenames"]
        if len(rows) != int(data["count of total results"]):
            raise ValueError(f"Check TGAZ result pagination for {term}")
        local = []
        for row in rows:
            xy = row.get("xy coordinates", "").split(",")
            if row["object type"] != "POINT" or len(xy) != 2:
                continue
            lon, lat = map(float, xy)
            if in_area(lon, lat, bounds):
                key = "tgaz:" + row["sys_id"]
                local.append(key)
                found[key] = dict(id=key, name=row["name"], kind="gazetteer", feature=row["feature type"],
                                  lon=lon, lat=lat, source="TGAZ", url=row["uri"], years=row["years"],
                                  text=f"{row['name']}，{row['feature type']}，记录年代 {row['years']}。")
        audit[term] = dict(returned=len(rows), in_area=local)
    return list(found.values()), audit


def main():
    stations = historical_rows()
    osm = json.loads((RAW / "osm_places.json").read_text())
    mcgd = mcgd_places()
    tgaz = json.loads((RAW / "tgaz_queries.json").read_text())
    lookups = {r["name"]: r for r in tgaz["queries"]}
    for i, s in enumerate(stations):
        names = {spelling(n) for n in (s["name"], s["alias"]) if n}
        gaz, s["tgaz_queries"] = tgaz_candidates(TGAZ_TERMS[i], lookups)
        pool = osm_candidates(names, osm["elements"]) + mcgd_candidates(names | set(ROMAN[i]), mcgd) + gaz
        s["candidates"] = sorted(pool, key=lambda c: c["id"])
        alias = f"，曾用名{s['alias']}" if s["alias"] else ""
        s["query"] = f"1985年黑龙江滨绥铁路开道绕行线的{s['name']}站{alias}，从亚布力起算的里程是{s['km']:g}公里。"
        print(s["name"], [c["name"] for c in s["candidates"]])
    OUT.mkdir(parents=True, exist_ok=True)
    save(OUT / "inputs.json", dict(source_workbook=SOURCE_BOOK, comparison_workbook=COMPARISON,
         source_book="《黑龙江省志·铁路志》表2-4，第79页", bbox_wsen=BBOX, mcgd_release=MCGD_URL,
         osm_timestamp=osm["osm3s"]["timestamp_osm_base"], tgaz_retrieved=tgaz["retrieved_utc"], stations=stations))


if __name__ == "__main__":
    main()
