"""Reproducible candidate coverage check. No historical coordinates are inferred."""
import argparse
import csv
import hashlib
import html
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BBOX = (126.3, 44.15, 131.35, 45.95)  # exploratory envelope, not a historical boundary


def source_label(path, root):
    path = path.resolve()
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def candidate_record(source, candidate, status):
    return {**candidate, **source, 'osm_name': candidate['name'],
            'osm_aliases': candidate.get('aliases', ''), 'candidate_status': status,
            'historical_status': 'unverified'}


def station_keys(value):
    if not value:
        return set()
    parts = re.split(r'[;；、|]', str(value))
    names = {re.sub(r'\s+', '', p) for p in parts if p.strip()}
    return {n[:-1] if n.endswith('站') else n for n in names if n}


def match_candidates(name, aliases, candidates):
    names, old_names = station_keys(name), station_keys(aliases)
    result = []
    for c in candidates:
        current = station_keys(c.get('name', ''))
        other = station_keys(c.get('aliases', ''))
        if names & current:
            basis = 'current_name'
        elif old_names & (current | other):
            basis = 'source_alias'
        elif names & other:
            basis = 'osm_alias'
        else:
            continue
        result.append({**c, 'match_basis': basis})
    return result


def audit_chainages(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['route']].append(row)
    issues = []
    for route, seq in groups.items():
        seq.sort(key=lambda x: int(x['order']))
        for prev, row in zip(seq, seq[1:]):
            if row['interval_km'] is None:
                issues.append(dict(route=route, name=row['name'], issue='missing_interval', delta_km=None))
                continue
            observed = row['chainage_km'] - prev['chainage_km']
            delta = observed - row['interval_km']
            if abs(delta) > 0.051 or observed <= 0:
                issues.append(dict(route=route, name=row['name'], issue='chainage_difference',
                                   delta_km=round(delta, 3)))
    return issues


def load_stations():
    path = ROOT / 'data/raw/gazetteer/stations_1985.csv'
    with path.open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r['order'] = int(r['order'])
        r['chainage_km'] = float(r['chainage_km'])
        r['interval_km'] = float(r['interval_km']) if r['interval_km'] else None
    ids = [r['record_id'] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate source record identifiers')
    if Counter(r['route'] for r in rows) != {'main': 56, 'kaidao': 8}:
        raise ValueError('Expected 56 main records and 8 diversion records')
    return rows


def write_csv(path, rows, columns):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def load_gpkg(path):
    import geopandas as gpd
    import pyogrio
    layers = [x[0] for x in pyogrio.list_layers(path)]
    rails, stations = [], []
    for layer in layers:
        if 'railways' in layer:
            g = gpd.read_file(path, layer=layer, bbox=BBOX).to_crs(4326)
            g['source_layer'] = layer
            rails.append(g)
        elif 'transport' in layer:
            g = gpd.read_file(path, layer=layer, bbox=BBOX).to_crs(4326)
            if 'fclass' in g:
                g = g[g.fclass.str.contains('railway|station|halt', case=False, na=False)]
                # Bus stations are not railway location candidates.
                g = g[~g.fclass.str.contains('bus|taxi|ferry|airport', case=False, na=False)]
                if not g.empty:
                    g['source_layer'] = layer
                    stations.append(g)
    if not rails:
        raise ValueError(f'No railway layer found in {layers}')
    import pandas as pd
    rail = gpd.GeoDataFrame(pd.concat(rails, ignore_index=True), crs=4326)
    poi = gpd.GeoDataFrame(pd.concat(stations, ignore_index=True), crs=4326) if stations else None
    candidates = []
    if poi is not None:
        for _, r in poi.iterrows():
            if r.geometry is None or r.geometry.is_empty:
                continue
            pt = r.geometry if r.geometry.geom_type == 'Point' else r.geometry.representative_point()
            candidates.append(dict(candidate_id=f"{r['source_layer']}:{r.get('osm_id', r.name)}",
                                   name=str(r.get('name', '') or ''), aliases='',
                                   longitude=pt.x, latitude=pt.y, feature_class=r.get('fclass', '')))
    return rail, candidates, layers


def load_overpass(path):
    import geopandas as gpd
    from shapely.geometry import LineString
    doc = json.loads(path.read_text())
    if doc.get('remark'):
        raise ValueError(f'Overpass returned incomplete/error response: {doc["remark"]}')
    rail_features, candidates = [], []
    for e in doc.get('elements', []):
        t = e.get('tags', {})
        if e['type'] == 'way' and e.get('geometry') and (
                t.get('railway') in {'rail', 'disused', 'abandoned', 'construction'}
                or 'disused:railway' in t or 'abandoned:railway' in t):
            coords = [(v['lon'], v['lat']) for v in e['geometry']]
            if len(coords) >= 2:
                rail_features.append(dict(osm_id=str(e['id']), name=t.get('name', ''),
                    fclass=t.get('railway', t.get('abandoned:railway', t.get('disused:railway', ''))),
                    railway_state=('abandoned' if 'abandoned:railway' in t else
                                   'disused' if 'disused:railway' in t else t.get('railway')),
                    geometry=LineString(coords), ref=t.get('ref', '')))
        if t.get('railway') in {'station', 'halt'}:
            p = e if 'lat' in e else e.get('center', {})
            if 'lat' in p and 'lon' in p:
                others = ';'.join(t.get(k, '') for k in ['name:zh', 'old_name', 'alt_name', 'loc_name'])
                candidates.append(dict(candidate_id=f"{e['type']}:{e['id']}", name=t.get('name', ''),
                    aliases=others, latitude=p['lat'], longitude=p['lon'], feature_class=t['railway']))
    if not rail_features:
        raise ValueError('No actual railway geometries in cached Overpass response')
    return gpd.GeoDataFrame(rail_features, crs=4326), candidates, ['overpass']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--gpkg', type=Path)
    parser.add_argument('--overpass', type=Path)
    args = parser.parse_args()
    rows = load_stations()
    out = ROOT / 'outputs'
    processed = ROOT / 'data/processed'
    out.mkdir(exist_ok=True); processed.mkdir(parents=True, exist_ok=True)
    issues = audit_chainages(rows)
    write_csv(out/'chainage_audit.csv', issues, ['route', 'name', 'issue', 'delta_km'])
    if not (args.gpkg or args.overpass):
        raise SystemExit('Provide --gpkg FILE or --overpass FILE; no synthetic map will be created.')
    source = (args.gpkg or args.overpass).resolve()
    rail, candidates, layers = load_gpkg(source) if args.gpkg else load_overpass(source)
    import geopandas as gpd
    import folium
    from shapely.geometry import Point
    # Exclude duplicate representations only when OSM identifier itself is identical.
    candidates = list({c['candidate_id']: c for c in candidates}.values())
    audit, matched = [], []
    for row in rows:
        hits = match_candidates(row['name'], row['aliases'], candidates)
        status = 'single_name_candidate' if len(hits) == 1 else 'ambiguous' if hits else 'not_found'
        audit.append({**row, 'candidate_count': len(hits), 'candidate_status': status,
                      'historical_status': 'unverified',
                      'candidate_ids': ';'.join(c['candidate_id'] for c in hits)})
        for c in hits:
            matched.append(candidate_record(row, c, status))
    write_csv(out/'station_coverage.csv', audit, list(audit[0]))
    write_csv(out/'station_candidates.csv', matched,
              list(rows[0]) + ['candidate_id', 'osm_name', 'osm_aliases', 'match_basis', 'longitude', 'latitude',
                              'feature_class', 'candidate_status', 'historical_status'])
    write_csv(processed/'osm_station_inventory.csv', candidates,
              ['candidate_id', 'name', 'aliases', 'longitude', 'latitude', 'feature_class'])
    rail['historical_status'] = 'unverified_modern_geometry'
    rail.to_file(processed/'railways_envelope.geojson', driver='GeoJSON')
    if matched:
        pts = gpd.GeoDataFrame(matched, geometry=[Point(c['longitude'], c['latitude']) for c in matched], crs=4326)
        pts.to_file(processed/'station_candidates.geojson', driver='GeoJSON')
    m = folium.Map(location=[45.0, 129.0], zoom_start=7, tiles='OpenStreetMap', control_scale=True)
    rail_group = folium.FeatureGroup(name='现代OSM铁路候选几何（未经1985年核验）', show=True)
    folium.GeoJson(rail.to_json(), style_function=lambda f: {
        'color': '#82746a' if f['properties'].get('fclass') in ['abandoned', 'disused'] else '#64748b',
        'weight': 2, 'opacity': .75},
        tooltip=folium.GeoJsonTooltip(fields=['name', 'fclass', 'historical_status'],
        aliases=['OSM名称', '类别', '年代核验'])).add_to(rail_group)
    rail_group.add_to(m)
    for route, label in [('main', '主表站点名称候选'), ('kaidao', '开道绕行线站点名称候选')]:
        group = folium.FeatureGroup(name=label, show=True)
        for c in matched:
            if c['route'] != route: continue
            e = lambda x: html.escape(str(x))
            page = ROOT / f'data/raw/gazetteer/pdf_{c["source_pdf_page"]}.png'
            popup = (f"<b>{e(c['record_id'])} {e(c['name'])}</b><br>来源表里程：{c['chainage_km']} km"
                     f"<br>路线：{e(route)} / 顺序 {c['order']}<br>OSM名称：{e(c['osm_name'])}<br>候选：{e(c['candidate_id'])}"
                     f"<br>匹配依据：{e(c['match_basis'])}<br><b>1985年位置：未核实</b>"
                     f"<br><a href='../data/raw/gazetteer/{page.name}' target='_blank'>查看原书页</a>")
            folium.CircleMarker([c['latitude'], c['longitude']],radius=5,
                color='#b45309' if c['candidate_status']=='ambiguous' else '#2563eb',
                fill=True, fill_opacity=.8, tooltip=f"{c['record_id']} {c['name']} · 待核",
                popup=folium.Popup(popup, max_width=330)).add_to(group)
        group.add_to(m)
    if matched:
        m.fit_bounds([[min(c['latitude'] for c in matched), min(c['longitude'] for c in matched)],
                      [max(c['latitude'] for c in matched), max(c['longitude'] for c in matched)]])
    folium.LayerControl(collapsed=False).add_to(m)
    m.get_root().html.add_child(folium.Element('''<div style="position:fixed;bottom:26px;left:16px;z-index:9999;background:white;padding:12px;max-width:350px;font:14px sans-serif;border:1px solid #bbb">
    <b>滨绥线1985重建 · 第一次覆盖检查</b><br>灰线是现代OSM铁路，蓝/橙点是名称候选。所有几何尚未完成历史核验。不是最终1985年线路。未定位记录见覆盖表。</div>'''))
    m.save(out/'working_map.html')
    counts = Counter(r['candidate_status'] for r in audit)
    lines = ['# 首轮数据覆盖报告', '', '本报告是现代候选数据可用性检查，尚未构成1985年线路重建。', '',
             f'- 史料：56条主表记录＋8条绕行线记录；共{len(set(r["name"] for r in rows))}个不同站名。',
             f'- 当前包络内铁路要素：{len(rail)}；车站候选实体：{len(candidates)}。',
             f'- 唯一名称候选：{counts["single_name_candidate"]}条；多候选：{counts["ambiguous"]}条；无名称命中：{counts["not_found"]}条。',
             '- 名称命中不等于站址确认；没有命中也不等于不存在旧线。',
             '- 所有候选历史状态为unverified；未调用LLM，未建立历史站址参考答案。',
             f'- 表内里程一致性告警：{len(issues)}条。', '', '## 两个重点区段', '']
    for title, selected in [('亚布力—治山主表', [r for r in audit if r['route']=='main' and 26<=r['order']<=30]),
                            ('开道绕行线', [r for r in audit if r['route']=='kaidao']),
                            ('牡丹江—绥芬河', [r for r in audit if r['route']=='main' and r['order']>=40])]:
        lines += [f'### {title}', '', '| 记录 | 站名 | 候选数 | 当前状态 |', '|---|---|---:|---|']
        lines += [f'| {r["record_id"]} | {r["name"]} | {r["candidate_count"]} | {r["candidate_status"]} |' for r in selected]
        lines += ['']
    lines += ['## 下一步', '', '核查候选站点身份及迁站史，补检未命中旧名；单独区分高岭子旧走向与开道绕行线。',
              '在牡绥改线区段查旧站、废线和历史图，不把现行主线直接当作1985走向。',
              '本轮不生成站点直线连接，不生成未核实的历史路线。']
    (out/'coverage_report.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    manifest = dict(run_time_utc=datetime.now(timezone.utc).isoformat(), source_file=source_label(source, ROOT),
                    source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    source_layers=layers, bbox=BBOX, crs='EPSG:4326',
                    attribution='© OpenStreetMap contributors; ODbL 1.0',
                    historical_confirmation='none', counts=dict(counts))
    (processed/'run_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({'records':len(rows),'rail_features':len(rail),'station_inventory':len(candidates),
                      'candidate_status':dict(counts),'chainage_warnings':issues}, ensure_ascii=False, indent=2))

if __name__ == '__main__': main()
