"""Build the offline pilot comparison using the same extent as the 3D scene."""
import base64
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from build_terrain_preview import ROOT, OUT, WEST, EAST, SOUTH, NORTH, KM_LON, KM_LAT, features, terrain


def relief_png():
    heights = terrain()[::-1].astype(float)
    ny, nx = heights.shape
    dx = (EAST-WEST)*KM_LON*1000/(nx-1)
    dy = (NORTH-SOUTH)*KM_LAT*1000/(ny-1)
    south, east = np.gradient(heights, dy, dx)
    light = (.52*east + .52*south + .68) / np.sqrt(1 + east**2 + south**2)
    depth = (heights - heights.min()) / np.ptp(heights)
    low = np.array([242, 241, 221])
    high = np.array([196, 213, 189])
    rgb = low + depth[:,:,None]*(high-low) + (light[:,:,None]-.68)*84
    buf = io.BytesIO()
    Image.fromarray(rgb.clip(0,255).astype('uint8')).save(buf, format='PNG')
    return buf.getvalue()


def build():
    assets = ROOT/'data/raw/terrain'
    vendor = assets/'vendor/leaflet'
    packet = json.loads((OUT/'model_input.json').read_text())
    data = dict(bounds=[WEST,SOUTH,EAST,NORTH], meters=[KM_LON*1000,KM_LAT*1000],
                modern=features('modern_rail'), old=features('historical_proxies'),
                stations=features('station_candidates'), packet=packet)
    matching = OUT / 'station_matching/开道线前三站.geojson'
    data['matching'] = json.loads(matching.read_text())['features'] if matching.is_file() else []
    template = Path(__file__).with_name('comparison_2d.html').read_text()
    for key, value in {
        '/* LEAFLET */': (vendor/'leaflet.js').read_text(),
        '/* STYLE */': (vendor/'leaflet.css').read_text(),
        '__RELIEF__': base64.b64encode(relief_png()).decode(),
        '__PHOTO__': base64.b64encode((assets/'s2cloudless-2020_yabuli.jpg').read_bytes()).decode(),
        '/* STREET */': Path(__file__).with_name('tencent_street.js').read_text(),
        '/* DATA */': json.dumps(data,ensure_ascii=False,separators=(',',':')),
    }.items():
        template = template.replace(key,value)
    target = OUT/'comparison_2d.html'
    target.write_text(template)
    print(target, len(data['modern']), len(data['old']), len(data['stations']))


if __name__ == '__main__':
    build()
