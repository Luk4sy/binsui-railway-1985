"""Retrieve former railway ways from OSM map tiles and resolve their full node geometry."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "https://api.openstreetmap.org/api/0.6"
OUT = Path(__file__).resolve().parents[1] / "data/raw/station_matching/full_line/gaolingzi_rails.json"


def get(url):
    request = Request(url, headers={"User-Agent": "HKUSTGZ UGOD5300 railway research"})
    with urlopen(request, timeout=55) as response:
        return json.load(response)["elements"]


def former(tags):
    states = ("abandoned", "disused", "razed", "demolished", "dismantled")
    return tags.get("railway") in states or any(tags.get(s+":railway") == "rail" for s in states)


def main():
    if OUT.exists() and OUT.with_suffix(".source.json").exists():
        return
    xs = [128.55, 128.67, 128.79, 128.91, 129.04]
    ys = [44.76, 44.865, 44.99]
    urls = [f"{BASE}/map.json?bbox={w},{s},{e},{n}" for w,e in zip(xs,xs[1:]) for s,n in zip(ys,ys[1:])]
    ids = set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for items in pool.map(get, urls):
            ids.update(e["id"] for e in items if e["type"] == "way" and former(e.get("tags", {})))
    full_urls = [f"{BASE}/way/{i}/full.json" for i in sorted(ids)]
    ways = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for way_id, items in zip(sorted(ids), pool.map(get, full_urls)):
            nodes = {n["id"]: {"lon": n["lon"], "lat": n["lat"]} for n in items if n["type"] == "node"}
            way = next(w for w in items if w["type"] == "way" and w["id"] == way_id)
            ways.append({k: way[k] for k in ("type", "id", "tags", "nodes", "version", "timestamp")})
            ways[-1]["geometry"] = [nodes[n] for n in way["nodes"]]
    raw = json.dumps({"elements": ways}, ensure_ascii=False, indent=2).encode() + b"\n"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(raw)
    meta = dict(map_urls=urls, way_urls=full_urls, acquired_utc=datetime.now(timezone.utc).isoformat(),
                sha256=hashlib.sha256(raw).hexdigest(), license="ODbL 1.0", attribution="© OpenStreetMap contributors")
    OUT.with_suffix(".source.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    print("Former railway ways", len(ways), [(w["id"], w["tags"].get("name")) for w in ways])


if __name__ == "__main__":
    main()
