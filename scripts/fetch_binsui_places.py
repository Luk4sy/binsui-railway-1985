"""Cache full-corridor place searches. Existing successful responses are reusable offline."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from opencc import OpenCC
from build_working_map import BBOX, ROOT, load_stations
from prepare_kaidao_candidates import RAW, save

FULL_RAW = RAW / "full_line"
FULL_OUT = ROOT / "outputs/full_line_matching"
TRAD = OpenCC("s2t")
OSM = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
TGAZ = ("https://chgis.hudci.org/tgaz/placename", "https://tgaz.fudan.edu.cn/tgaz/placename")
TAGS = ('[place][name]', '[railway~"^(station|halt|abandoned_station|disused_station)$"]',
        '["abandoned:railway"~"^(station|halt)$"]', '["disused:railway"~"^(station|halt)$"]',
        '["railway:historic"~"^(station|halt)$"]', '["demolished:railway"~"^(station|halt)$"]',
        '[railway~"^(disused|abandoned)$"][name]', '[public_transport=station][train=yes]')


def terms(row):
    names = [row["name"], *row["aliases"].split(";")]
    if row["name"] == "明新屯":
        names.append("明新")
    return sorted({v for n in names if n for v in (n, TRAD.convert(n))})


def get_bytes(url, timeout):
    req = Request(url, headers={"User-Agent": "HKUSTGZ-UGOD5300 Binsui railway research"})
    with urlopen(req, timeout=timeout) as response:
        return response.read()


def fetch_osm():
    file = FULL_RAW / "osm_places.json"
    meta = file.with_suffix(".source.json")
    if file.exists() and meta.exists():
        if hashlib.sha256(file.read_bytes()).hexdigest() != json.loads(meta.read_text())["sha256"]:
            raise ValueError("Invalid OSM snapshot checksum")
        return
    west, south, east, north = BBOX
    q = "[out:json][timeout:90];(" + "".join(f"nwr{tag}({south},{west},{north},{east});" for tag in TAGS) + ");out center;"
    raw = get_bytes(OSM + "?" + urlencode({"data": q}), 110)
    data = json.loads(raw)
    if data.get("remark") or not data.get("elements"):
        raise ValueError("Incomplete Overpass response")
    file.write_bytes(raw)
    save(meta, dict(endpoint=OSM, query=q, acquired_utc=datetime.now(timezone.utc).isoformat(),
                    osm_timestamp=data["osm3s"]["timestamp_osm_base"], features=len(data["elements"]),
                    sha256=hashlib.sha256(raw).hexdigest(), license="ODbL 1.0", attribution="© OpenStreetMap contributors"))


def fetch_term(term):
    failures = []
    for base in TGAZ:
        url = base + "?" + urlencode({"n": term, "fmt": "json"})
        try:
            reply = json.loads(get_bytes(url, 20))
            if "placenames" not in reply or "count of total results" not in reply:
                raise ValueError("Missing result fields")
            return dict(name=term, url=url, response=reply)
        except (OSError, ValueError) as error:
            failures.append(str(error))
    return dict(name=term, url=url, error=" / ".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retry-errors", action="store_true")
    opts = parser.parse_args()
    FULL_RAW.mkdir(exist_ok=True, parents=True)
    fetch_osm()
    file = FULL_RAW / "tgaz_queries.json"
    cached = json.loads(file.read_text())["queries"] if file.exists() else []
    saved = {v["name"]: v for v in cached if not (opts.retry_errors and "error" in v)}
    # The pilot queried the same API and stored the original responses and retrieval time.
    pilot = json.loads((RAW / "tgaz_queries.json").read_text())
    for v in pilot["queries"]:
        if "response" in v:
            saved.setdefault(v["name"], {**v, "retrieved_utc": pilot["retrieved_utc"]})
    required = sorted({term for s in load_stations() for term in terms(s)})
    missing = [term for term in required if term not in saved]
    if not missing and file.exists():
        return
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, item in enumerate(pool.map(fetch_term, missing), 1):
            saved[item["name"]] = {**item, "retrieved_utc": datetime.now(timezone.utc).isoformat()}
            if i % 25 == 0:
                print(f"TGAZ {i}/{len(missing)}", flush=True)
    save(file, dict(retrieved_utc=datetime.now(timezone.utc).isoformat(), queries=[saved[t] for t in required]))
    print("TGAZ terms", len(required), "errors", sum("error" in saved[t] for t in required))


if __name__ == "__main__":
    main()
