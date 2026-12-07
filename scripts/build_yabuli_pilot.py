"""Build same-extent maps and GIS layers from the archived station tables and OSM snapshot."""
import csv
import json
from pathlib import Path
from html import escape
import geopandas as gpd
import folium
from folium.plugins import DualMap
from pyproj import Geod
from shapely.geometry import LineString, Point, box

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/yabuli_zhishan'
AREA = box(128.57, 44.78, 129.08, 44.98)
GEOD = Geod(ellps='WGS84')
NOTES = {
    '杜草': '分局志第837页（PDF 678）：车站在杜草隧道北出口近处。省志第74–75页（PDF 103–104）：两隧道平行；约3.85、3.90公里。洞口与站中心有距离。',
    '治山': '省志表2-3和2-4共同端点，两套里程分别为258.6、47.2公里。分局志第75–76页（PDF 126–127）仍列治山，曾用名萨拉河子。站中心坐标待查。',
    '虎峰': '分局志第837页（PDF 678）：1990年修筑复线，站场向西移动60米。现站点只作区域参照。',
    '高岭子': '分局志第76页（PDF 127）表2-1-4注：1993年8月1日封闭高岭子线，客货列车改走开道线。',
}


def read_rows(path):
    with path.open(encoding='utf-8-sig') as stream:
        return list(csv.DictReader(stream))


def main():
    OUT.mkdir(exist_ok=True)
    stations = read_rows(ROOT / 'outputs/亚布力至治山_站址核查.csv')
    matches = {}
    for r in read_rows(ROOT / 'outputs/station_candidates.csv'):
        matches.setdefault(r['record_id'], []).append(r)
    points, packet = {}, []
    for row in stations:
        name = row['站名']
        note = NOTES.get(name, '1985年站名与站序见省志表' + row['省志表号'] + '，历史站址待查。')
        candidates = []
        for match in matches.get(row['记录编号'], []):
            lon, lat = float(match['longitude']), float(match['latitude'])
            candidates.append(dict(id=match['candidate_id'], lon=lon, lat=lat, name=match['osm_name']))
            points[match['candidate_id']] = dict(name=name, evidence=NOTES.get(name, '现代同名站，1985年原址待核。'),
                                osm_id=match['candidate_id'], geometry=Point(lon, lat))
        packet.append(dict(row=row['记录编号'], route=row['1985年线路'], name=name,
                           aliases=row['曾用名'], km=float(row['本线中心里程_km']), source='省志 表'+row['省志表号']+' 第'+row['印刷页']+'页',
                           evidence=note, candidates=candidates))
    modern, historical = [], []
    raw = json.loads((ROOT / 'data/raw/overpass_railways.json').read_text())
    for e in raw['elements']:
        t = e.get('tags', {})
        if e['type'] != 'way' or not e.get('geometry') or 'railway' not in t:
            continue
        line = LineString([(c['lon'], c['lat']) for c in e['geometry']])
        clipped = line.intersection(AREA)
        if clipped.is_empty or clipped.geom_type not in {'LineString','MultiLineString'}:
            continue
        modern.append(dict(osm_id=str(e['id']), name=t.get('name','未命名'), state=t['railway'], geometry=clipped))
        if e['id'] in {181492133,554597913}:
            historical.append(dict(osm_id=str(e['id']), status='地物候选，现代几何近似',
                                   length_m=round(GEOD.geometry_length(line)), evidence=NOTES['杜草'],geometry=line))
    if len(historical) != 2:
        raise ValueError('缺少双隧道几何，请检查快照')
    layers = {}
    for name, records in [('modern_rail',modern),('historical_proxies',historical),('station_candidates',list(points.values()))]:
        layers[name] = gpd.GeoDataFrame(records, crs=4326)
        layers[name].to_file(OUT / 'pilot.gpkg',layer=name,driver='GPKG')
    for tunnel in historical:
        north = max(tunnel['geometry'].boundary.geoms, key=lambda p:p.y)
        for r in packet:
            if r['name']=='杜草':
                r.setdefault('landmarks',[]).append(dict(id=tunnel['osm_id'],type='候选隧道北端，站中心待查',lon=north.x,lat=north.y,length_m=tunnel['length_m']))
    (OUT/'model_input.json').write_text(json.dumps(packet,ensure_ascii=False,indent=2))
    m = DualMap(tiles='OpenStreetMap',location=[44.88,128.82],zoom_start=10)
    for pane in (m.m1,m.m2):
        pane.fit_bounds([[AREA.bounds[1],AREA.bounds[0]],[AREA.bounds[3],AREA.bounds[2]]])
    folium.GeoJson(layers['modern_rail'],style_function=lambda f:dict(
        color='#205f80' if f['properties']['name']=='滨绥线' else '#90979b',weight=3,
        dashArray=None if f['properties']['state']=='rail' else '5 5'),
        tooltip=folium.GeoJsonTooltip(fields=['name','state'],aliases=['线路','OSM状态'])).add_to(m.m2)
    for r in historical:
        portal = max(r['geometry'].boundary.geoms, key=lambda pt:pt.y)
        folium.CircleMarker([portal.y,portal.x],radius=6,color='#993e16',fill=True,
            tooltip='杜草 · 隧道北端候选',popup='分局志第837页记载车站靠近北出口。此点为现代隧道北端，站中心仍待核。').add_to(m.m1)
        folium.PolyLine([(y,x) for x,y in r['geometry'].coords],color='#c46417',weight=5,dash_array='6 7',
                        tooltip='杜草双隧道候选 · '+str(r['length_m'])+' 米',popup=r['evidence']).add_to(m.m1)
    for r in points.values():
        name = r['name']
        for pane in (m.m1,m.m2):
            folium.CircleMarker([r['geometry'].y,r['geometry'].x],radius=5,color='#20665e',
                fill=True,fill_opacity=1,tooltip=name,popup=name+' · '+r['evidence']).add_to(pane)
    title = """<style>.pilot{position:fixed;top:10px;z-index:9999;background:white;padding:6px 12px;font:600 15px sans-serif;border-radius:4px}</style>
    <div class="pilot" style="left:6%">1985 · 历史证据与候选站址</div><div class="pilot" style="left:56%">2026 · 现代铁路参照</div>"""
    sequences = []
    for route in dict.fromkeys(r['route'] for r in packet):
        seq=' → '.join(r['name'] for r in packet if r['route']==route)
        sequences.append('<b>'+escape(route)+'</b>　'+escape(seq))
    caption = '<aside style="position:fixed;bottom:25px;left:8px;max-width:46%;z-index:9999;background:white;padding:8px;font:13px/1.6 sans-serif">'+ '<br>'.join(sequences) + '<br>站序据省志表2-3、2-4。绿点为现代同名候选；橙色虚线为双隧道位置估计。其余历史线位待查。两侧底图均为现代。<details><summary>治山与封线依据</summary>治山在两表中均为端点，站中心待查。分局志第76页表2-1-4记载高岭子线于1993年8月1日封闭。</details><br>右图蓝线为滨绥线，灰线为其他或未命名轨道。数据 © OpenStreetMap contributors，2026-11-02。</aside>'
    m.get_root().html.add_child(folium.Element(title+caption))
    m.save(OUT/'comparison.html')


if __name__ == '__main__':
    main()
