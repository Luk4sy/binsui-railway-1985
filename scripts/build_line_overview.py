"""Build the offline whole-line station index from the source workbook and GIS outputs."""
import base64
import csv
import io
import json
import math
from pathlib import Path
from PIL import Image, ImageDraw
from shapely.geometry import LineString
from shapely.ops import substring

from infer_1985 import active_binsui

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs'
RELIEF_EXTENT = (14058602.578, 5488684.448, 14622864.224, 5772340.302)  # EPSG:3857
PILOT = 'yabuli_zhishan/1985影像寻线'
SURVEY = '全线1985影像核查'


def apply_imagery(segments):
    """Join dated image evidence to the unique source-table interval, preserving the GIS control."""
    index = {f['properties']['start']: f for f in segments}
    pilot = OUT/PILOT/'影像支持的新增区段.geojson'
    survey = OUT/SURVEY/'新增影像推测区段.geojson'
    checks = OUT/SURVEY/'25段影像核查.csv'
    if checks.exists():
        with checks.open(encoding='utf-8-sig') as src:
            for row in csv.DictReader(src):
                prop = index[row['编号']]['properties']
                prop['image_review'] = row['判定']+'。'+row['依据']
                prop['evidence_file'] = SURVEY+'/核查结果.html#s-'+row['编号']
    for path, proof in ((pilot, PILOT+'/影像寻线对照.html'), (survey, SURVEY+'/核查结果.html')):
        if not path.exists():
            continue
        for feature in json.loads(path.read_text())['features']:
            e = feature['properties']
            target = index[e['id']]
            prop = target['properties']
            if target['geometry'] or prop['names'] != e['name'] or feature['geometry']['type'] != 'LineString':
                raise ValueError(f"Conflicting image result for {e['id']}")
            if path == pilot:
                r = e['evidence']
                note = (f"已有旧线记录 {r['保留旧轨迹公里']:.2f} 公里。接入 1985 年 5 月 14 日、5 月 21 日和 11 月 6 日独立提取的线路后，"
                        f"全段分别为 {r['五月推测全段公里']:.2f}、{r['5月21日复查全段公里']:.2f}、{r['十一月推测全段公里']:.2f} 公里。")
            else:
                note = e['evidence_text']
            prop.update(gis_reason=prop['reason'], gis_network=prop['network'], network='landsat',
                        reason=e['status'], tier='imagery', tier_label=e.get('confidence','1985 年影像推测'),
                        status='inferred', network_label='1985 年 Landsat 影像', image_note=note,
                        image_items=e['image_items'], evidence_file=proof if path==pilot else proof+'#s-'+e['id'], imagery_evidence=e)
            target['geometry'] = feature['geometry']
    summary = {}
    for group in ('main', 'kaidao'):
        fs = [f for f in segments if f['properties']['route'] == group]
        drawn = [f for f in fs if f['geometry']]
        summary[group] = dict(records=len(fs)+1, intervals=len(fs), drawn=len(drawn),
                              images=sum(f['properties']['tier']=='imagery' for f in drawn),
                              drawn_historical_km=round(sum(f['properties']['historical_km'] for f in drawn),1))
    (OUT/'1985滨绥线综合重建.geojson').write_text(json.dumps(dict(type='FeatureCollection',features=segments,
        attribution='USGS Landsat Collection 2 and © OpenStreetMap contributors / Geofabrik'),ensure_ascii=False))
    with (OUT/'全线区段重建核查.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['起站编号','终站编号','区段','史料公里','现行判定','依据','影像复核','原表位置'])
        for f in segments:
            s = f['properties']
            writer.writerow([s['start'],s['end'],s['names'],s['historical_km'],s['tier_label'],s.get('image_note',s['reason']),
                             s.get('image_review',''), '、'.join(s['source_cells'])])
    return summary


def static_maps(relief_path, stations, segments, lines, modern_stations):
    """Draw the initial main-line view for readers that cannot run Leaflet."""
    with Image.open(relief_path) as image:
        terrain = image.convert('RGB')
    terrain = Image.blend(Image.new('RGB', terrain.size, '#e9efe8'), terrain, .49)
    west, south, east, north = RELIEF_EXTENT

    def pixel(lon, lat):
        x = 6378137 * math.radians(lon)
        y = 6378137 * math.asinh(math.tan(math.radians(lat)))
        return ((x-west)/(east-west)*terrain.width, (north-y)/(north-south)*terrain.height)

    def markers(draw, points, color, radius):
        for lon, lat in points:
            x, y = pixel(lon, lat)
            draw.ellipse((x-radius,y-radius,x+radius,y+radius), fill='#fffef7', outline=color, width=3)

    def encode(image):
        image.thumbnail((1200, 700), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        image.save(buf, 'JPEG', quality=88, optimize=True)
        return base64.b64encode(buf.getvalue()).decode()

    historical, present = terrain.copy(), terrain.copy()
    left, right = ImageDraw.Draw(historical), ImageDraw.Draw(present)
    for f in segments:
        if f['properties']['route'] != 'main' or not f['geometry']:
            continue
        points = [pixel(*p) for p in f['geometry']['coordinates']]
        if f['properties']['tier'] in ('pair','imagery'):
            path = LineString(points)
            color = '#a43c52' if f['properties']['tier'] == 'imagery' else '#633e83'
            for start in range(0, math.ceil(path.length), 30):
                dash = substring(path, start, min(start + 20, path.length))
                left.line(list(dash.coords), fill=color, width=8)
        else:
            left.line(points, fill='#633e83', width=8)
    for s in stations:
        if s['route'] == 'main':
            color = '#40305a' if s['review']['status'] == 'supported' else '#94743c'
            markers(left, ((lon,lat) for _,lat,lon in s['hits']), color, 6)
    for line in lines:
        right.line([pixel(*p) for p in line['coordinates']], fill='#197c70', width=7)
    markers(right, (s['geometry']['coordinates'] for s in modern_stations), '#1b635a', 5)
    return encode(historical), encode(present)


def main():
    results=OUT/'full_line_matching'
    inputs=json.loads((results/'inputs.json').read_text())
    audit=json.loads((results/'核查摘要.json').read_text())
    segments=json.loads((OUT/'1985区段推断.geojson').read_text())['features']
    route_summary=apply_imagery(segments)
    raw=json.loads((ROOT/'data/raw/station_matching/full_line/track_ways.json').read_text())
    stations, named = [], {}
    for s in inputs['stations']:
        review=audit['reviews'][s['id']]
        site=next((c for c in review['candidates'] if c['id']==review['chosen']),None)
        hits=[[site['name'],site['lat'],site['lon']]] if site else []
        stations.append({k:v for k,v in s.items() if k not in ('query','terms','candidates','tgaz_queries')} |
                        dict(review=review, interval=s['interval_km'], hits=hits))
        for c in s['candidates']:
            if c['kind']=='station':
                named[c['id']]=dict(properties=dict(osm_id=c['id'],name=c['name']),
                                    geometry=dict(coordinates=[c['lon'],c['lat']]))
    def line(w):
        return dict(type='LineString',coordinates=[[pt['lon'],pt['lat']] for pt in w['geometry']])
    lines=[line(w) for w in raw['elements'] if active_binsui(w['tags'])]
    ref_ids={i:k for k,ids in audit['reference_ways'].items() for i in ids}
    legacy=[dict(id=w['id'],name=w['tags']['name'],geometry=line(w),group=ref_ids[w['id']])
            for w in raw['elements'] if w['id'] in ref_ids]
    assert len(stations)==64 and len(segments)==62 and lines
    vendor=ROOT/'data/raw/terrain/vendor/leaflet'
    template=Path(__file__).with_name('line_overview.html').read_text()
    photos=ROOT/'data/raw/binsui_basemaps'
    static_historical,static_modern=static_maps(photos/'relief.jpg',stations,segments,lines,named.values())
    summary=route_summary['main']
    # Regrid geographic Sentinel imagery to the Mercator rows of Leaflet's overlay.
    photo=Image.open(photos/'satellite.jpg')
    merc=lambda deg: math.asinh(math.tan(math.radians(deg)))
    top,bottom=merc(45.95),merc(44.15)
    projected=Image.new('RGB',photo.size)
    for y in range(photo.height):
        lat=math.degrees(math.atan(math.sinh(top+(bottom-top)*(y+.5)/photo.height)))
        row=min(photo.height-1,int((45.95-lat)/1.8*photo.height))
        projected.paste(photo.crop((0,row,photo.width,row+1)),(0,y))
    buf=io.BytesIO()
    projected.save(buf,'JPEG',quality=90)
    tunnels=[[[p['lat'],p['lon']] for p in w['geometry']] for w in raw['elements'] if w['type']=='way' and w['id'] in (181492133,554597913)]
    for token,value in [('/* CSS */',(vendor/'leaflet.css').read_text()),('/* JS */',(vendor/'leaflet.js').read_text()),
                        ('/* STREET */',Path(__file__).with_name('tencent_street.js').read_text()),
                        ('__SURVEY_LINK__',('<a data-root-file="全线1985影像核查/核查结果.html" href="全线1985影像核查/核查结果.html">25 段影像核查</a>' if (OUT/SURVEY/'核查结果.html').exists() else '')),
                        ('__STATIC_HISTORICAL__',static_historical),('__STATIC_MODERN__',static_modern),
                        ('__MAIN_SUMMARY__',f"主线已绘 {summary['drawn']} / {summary['intervals']} 段，含影像推测 {summary['images']} 段，覆盖史料里程 {summary['drawn_historical_km']} 公里。"),
                        ('/* RELIEF_EXTENT */',json.dumps(RELIEF_EXTENT)),
                        ('__RELIEF__',base64.b64encode((photos/'relief.jpg').read_bytes()).decode()),
                        ('__PHOTO__',base64.b64encode(buf.getvalue()).decode()),
                        ('/* DATA */',json.dumps(dict(stations=stations,lines=lines,segments=segments,modernStations=list(named.values()),
                                                     tunnels=tunnels,legacy=legacy,summary=route_summary),ensure_ascii=False,separators=(',',':')))]: 
        template=template.replace(token,value)
    (OUT/'全线车站总览.html').write_text(template)
    link=OUT/'yabuli_zhishan/full_line.html'
    if not link.exists():
        link.symlink_to('../全线车站总览.html')
    print(len(stations),len(lines), 'station records / modern named rail geometries')


if __name__=='__main__':
    main()
