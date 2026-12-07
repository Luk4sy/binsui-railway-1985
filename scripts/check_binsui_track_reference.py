"""Independent local topology check for multi-date bends, including station switches in the source PBF."""
import json
from itertools import product
import osmium
import pyogrio
from pyproj import Geod
from shapely.geometry import LineString,shape
from shapely.ops import transform
from binsui_track_matching import RailNetwork
from check_binsui_1985 import OUT,ROOT,TO_UTM,TO_LL,read,write_json,match,coord_geometry,inputs
from publish_binsui_1985 import thresholds

class Ways(osmium.SimpleHandler):
    def __init__(self,ids):
        super().__init__()
        self.ids=ids
        self.elements=[]
    def way(self,w):
        if w.id not in self.ids:
            return
        self.elements.append(dict(type="way",id=w.id,tags=dict(w.tags),nodes=[n.ref for n in w.nodes],
                             geometry=[dict(lon=n.location.lon,lat=n.location.lat) for n in w.nodes]))

def relevant(tag):
    return (tag.get("railway") in {"rail","disused","abandoned","razed","dismantled"}
            and tag.get("highspeed")!="yes" and "客专" not in tag.get("name","")
            and not (tag.get("start_date","")[:4].isdigit() and int(tag["start_date"][:4])>1985))

def main():
    data=read(OUT/"寻线试验.json")
    refs=inputs()[0]
    paths=read(OUT/"仅供核查的影像路径.geojson")["features"]
    pbf=next((ROOT/"data/raw/geofabrik").glob("*.osm.pbf"))
    results={}
    for k,m in data["measurements"].items():
        if "+" in k or k=="D07":
            continue
        for n,o in enumerate(m["options"]):
            hist=refs[k]["properties"]["historical_km"]
            issues,_=thresholds(k,m["block"],o,hist,data)
            if issues!=["已有轨迹或保留区段的盲测不足以佐证"] or len(o["available"])<3:
                continue
            bounds=transform(TO_LL,LineString([TO_UTM(*pt) for pt in o["anchor_coords"]]).buffer(3500)).bounds
            table=pyogrio.read_dataframe(pbf,layer="lines",bbox=bounds,columns=["osm_id"],
                                         where="railway IN ('rail','abandoned','disused','dismantled','razed')")
            ways=Ways(set(map(int,table.osm_id)))
            ways.apply_file(str(pbf),locations=True)
            sites={str(i):dict(kind="station",lon=pt[0],lat=pt[1]) for i,pt in enumerate(o["anchor_coords"])}
            net=RailNetwork("pbf",ways.elements,sites,relevant)
            alternatives=[]
            for (a,dx),(b,dy) in product(net.nodes.get("0",{}).items(),net.nodes.get("1",{}).items()):
                path,length=net.shortest(a,b)
                if len(path)<2:
                    continue
                geom=LineString([TO_UTM(*net.coords[j]) for j in path])
                source_ids=sorted({net.edges[i][j][1] for i,j in zip(path,path[1:])})
                alternatives.append((length+dx+dy,tuple(path),geom,dx,dy,source_ids))
            record=dict(ways_examined=len(ways.elements),options=len(alternatives),
                        nearest_m=[round(net.gaps.get(str(j),999999),1) for j in range(2)],
                        pbf=pbf.name,source_bbox=bounds,supports=False)
            if alternatives:
                by_width=sorted(alternatives,key=lambda v:v[0])
                total,_,geo,left,right,wayids=by_width[0]
                actual=[transform(TO_UTM,shape(f["geometry"])) for f in paths if f["properties"].get("job")==k and
                        f["properties"].get("option")==n and f["properties"].get("part")=="影像搜索路径"]
                matches=[round(match(line,geo),4) for line in actual]
                km=geo.length/1000+o["retained_km"]
                lons,lats=zip(*coord_geometry(geo)["coordinates"])
                ellipsoid_km=Geod(ellps="WGS84").line_length(lons,lats)/1000+o["retained_km"]
                near=[v[2] for v in by_width if v[0]<=total*1.01]
                agree=all(match(geo,alt)>=.70 for alt in near)
                waytags={str(w["id"]):w["tags"] for w in ways.elements if w["id"] in wayids}
                record.update(track_km=round(km,3),ellipsoid_km=round(ellipsoid_km,3),baseline_shortest_km=refs[k]["properties"].get("shortest_tested_km"),snap_m=[round(left,1),round(right,1)],matches=matches,
                              way_ids=wayids,way_tags=waytags,geometry=coord_geometry(geo),closest_routes_agree=agree,
                              supports=(min(matches)>=.70 and max(abs(km-hist),abs(ellipsoid_km-hist))<=min(.8,.08*hist) and agree))
            results[f"{k}_{n}"]=record
            print(k, len(alternatives),record.get("track_km"),record.get("matches"),record["supports"],flush=True)
    write_json(OUT/"独立铁路图形核查.json",results)
if __name__=="__main__":
    main()
