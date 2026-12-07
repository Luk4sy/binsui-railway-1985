"""Build the historical/modern imagery pair from a georeferenced TM crop."""
import base64
import io
import json
import math
from pathlib import Path
from PIL import Image
from build_terrain_preview import ROOT, OUT, features

ITEM = 'LT05_L2SP_116029_19850514_02_T2'
SOURCE = 'https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/'+ITEM


def build():
    vendor=ROOT/'data/raw/terrain/vendor/leaflet'
    study = OUT/'1985影像寻线'
    corrected = study/'05-14配准真彩.tif'
    calibrated = corrected.exists() and (study/'试验统计.json').exists()
    if calibrated:
        reg = json.loads((study/'试验统计.json').read_text())['registration']
        note = f"5 月影像已与 1985 年 11 月 6 日的 Tier 1 影像对齐。在 {reg['validation_patches']} 个留出位置，两景的相对误差中位数为 {reg['after_median_m']} 米。"
    else:
        note = "此图使用 Tier 2 产品的原始定位，地物可能存在明显偏移。"
    with Image.open(corrected if calibrated else ROOT/'data/raw/landsat/yabuli_19850514.tif') as im:
        assert 3857 in im.tag_v2[34735]
        _,_,_,west,north,_=im.tag_v2[33922]
        dx,dy,_=im.tag_v2[33550]
        east,south=west+dx*im.width,north-dy*im.height
        if 'A' in im.getbands():
            assert im.getchannel('A').getextrema()==(255,255)
        def ll(x,y):
            return [math.degrees(math.atan(math.sinh(y/6378137))),math.degrees(x/6378137)]
        bounds=[ll(west,south),ll(east,north)]
        print('EPSG:3857 extent in degrees:',bounds)
        buf=io.BytesIO()
        im.convert('RGB').save(buf,'JPEG',quality=95)
    d=dict(bounds=bounds,photo='data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode(),
           packet=json.loads((OUT/'model_input.json').read_text()),modern=features('modern_rail'))
    text=Path(__file__).with_name('landsat_pilot.html').read_text()
    for token,value in [('/* CSS */',(vendor/'leaflet.css').read_text()),('/* JS */',(vendor/'leaflet.js').read_text()),
                        ('__SOURCE__',SOURCE),('__ALIGNMENT__',note),
                        ('__STUDY__',' · <a href="1985影像寻线/影像寻线对照.html">查看旧铁轨影像试验</a>' if (study/'影像寻线对照.html').exists() else ''),
                        ('/* DATA */',json.dumps(d,ensure_ascii=False,separators=(',',':')))]: 
        text=text.replace(token,value)
    (OUT/'1985卫星影像对照.html').write_text(text)


if __name__=='__main__':
    build()
