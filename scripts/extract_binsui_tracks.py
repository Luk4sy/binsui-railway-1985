"""Extract rail geometry (with real OSM nodes), former railways and station-site landmarks."""
import hashlib
import json

import osmium

from build_working_map import BBOX, ROOT
from fetch_binsui_places import FULL_RAW
from prepare_kaidao_candidates import save

PBF = ROOT / "data/raw/geofabrik/heilongjiang-261205.osm.pbf"
OLD = {"abandoned", "disused", "razed", "dismantled", "demolished", "preserved"}


def inside(x, y):
    w, s, e, n = BBOX
    return w <= x <= e and s <= y <= n


def landmark(tags):
    name = tags.get("name", "")
    return bool(name) and (
        tags.get("historic") in ("railway_station", "train_station") or
        tags.get("railway") in ("historic_station", "former_station") or
        any(end in name for end in ("车站旧址", "火车站旧址", "站旧址", "车站遗址", "站遗址", "火车站旧站房")) or
        (tags.get("building") == "train_station" and (tags.get("historic") or "旧" in name or "老" in name)))


class Extract(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.ways, self.landmarks = [], []

    def node(self, obj):
        if len(obj.tags) and obj.location.valid() and inside(obj.location.lon, obj.location.lat) and landmark(obj.tags):
            self.landmarks.append(dict(type="node", id=obj.id, tags=dict(obj.tags), lon=obj.location.lon, lat=obj.location.lat))

    def way(self, obj):
        t = obj.tags
        rail = (t.get("railway") in OLD or any(t.get(s+":railway") == "rail" for s in OLD)
                or (t.get("railway") == "rail" and any(w in t.get("name", "") for w in ("滨绥", "牡绥", "高岭子"))))
        is_site = landmark(t)
        if not (rail or is_site):
            return
        points = [dict(lon=n.lon, lat=n.lat) for n in obj.nodes if n.location.valid()]
        if not points or not any(inside(pt["lon"], pt["lat"]) for pt in points):
            return
        if len(points) != len(obj.nodes):
            raise ValueError(f"Missing track geometry on OSM way {obj.id}")
        attrs = dict(type="way", id=obj.id, tags=dict(t))
        if is_site:
            center = {k: (min(p[k] for p in points)+max(p[k] for p in points))/2 for k in ("lon","lat")}
            self.landmarks.append(dict(**attrs, center=center))
        if rail:
            self.ways.append(dict(**attrs, nodes=[n.ref for n in obj.nodes], geometry=points))


def main():
    source = json.loads(PBF.with_suffix(".source.json").read_text())
    if hashlib.sha256(PBF.read_bytes()).hexdigest() != source["sha256"]:
        raise ValueError("Invalid PBF checksum")
    with osmium.io.Reader(str(PBF)) as reader:
        timestamp = reader.header().get("osmosis_replication_timestamp")
    handler = Extract()
    handler.apply_file(str(PBF), locations=True)
    save(FULL_RAW/"track_ways.json", dict(timestamp=timestamp, pbf_sha256=source["sha256"], elements=handler.ways))
    save(FULL_RAW/"station_landmarks.json", dict(timestamp=timestamp, elements=handler.landmarks))
    print(timestamp, len(handler.ways), "track ways", len(handler.landmarks), "landmarks")


if __name__ == "__main__":
    main()
