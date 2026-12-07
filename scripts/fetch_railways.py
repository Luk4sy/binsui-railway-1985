"""Optional refresh; cached raw response is the reproducible input."""
import hashlib
import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://maps.mail.ru/osm/tools/overpass/api/interpreter'
QUERY = '''[out:json][timeout:60];(
way[railway~"^(rail|disused|abandoned|construction)$"](44.15,126.3,45.95,131.35);
way["abandoned:railway"](44.15,126.3,45.95,131.35);
way["disused:railway"](44.15,126.3,45.95,131.35);
nwr[railway~"^(station|halt)$"](44.15,126.3,45.95,131.35);
);out body geom;'''

if __name__ == '__main__':
    target = ROOT / 'data/raw/overpass_railways.json'
    if target.exists():
        raise SystemExit('Cached source exists. Archive it first before explicitly requesting a new snapshot.')
    request = urllib.request.Request(ENDPOINT+'?'+urllib.parse.urlencode({'data':QUERY}),
        headers={'User-Agent':'HKUSTGZ-UGOD5300-BinsuiResearch/0.1'})
    with urllib.request.urlopen(request, timeout=90) as response:
        raw = response.read()
    data = json.loads(raw)
    if data.get('remark') or not data.get('elements'):
        raise ValueError('Incomplete or empty Overpass response; not saving as valid source')
    target.write_bytes(raw)
    meta = dict(endpoint=ENDPOINT,query=QUERY,acquired_utc=datetime.now(timezone.utc).isoformat(),
                osm_timestamp=data['osm3s']['timestamp_osm_base'],sha256=hashlib.sha256(raw).hexdigest(),
                license='ODbL 1.0',attribution='© OpenStreetMap contributors')
    target.with_suffix('.source.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
    print('Saved',target)
