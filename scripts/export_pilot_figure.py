"""Export a two-panel offline PDF from the pilot GeoPackage with bundled Python."""
import json
import subprocess
from pathlib import Path
from math import cos, radians
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont


out = Path(__file__).resolve().parents[1] / 'outputs/yabuli_zhishan'
root = out.parents[1]
def features(layer):
    read = 'import geopandas as g,sys;print(g.read_file(sys.argv[1],layer=sys.argv[2]).to_json())'
    data = subprocess.check_output([root/'.venv/bin/python','-c',read,out/'pilot.gpkg',layer])
    return json.loads(data)['features']
pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
c = Canvas(str(out/'双时期对照.pdf'),pagesize=(880,450))
def label(x,y,text,size=11,color='#25373c'):
    c.setFillColor(color)
    c.setFont('STSong-Light',size)
    c.drawString(x,y,text)
def xy(lon,lat,left):
    return left+(lon-128.57)*780,145+(lat-44.78)*780/cos(radians(44.88))
def line(g,left):
    for part in ([g['coordinates']] if g['type']=='LineString' else g['coordinates']):
        path=c.beginPath()
        for i,(x,y) in enumerate(part):
            (path.lineTo if i else path.moveTo)(*xy(x,y,left))
        c.drawPath(path)
label(28,415,'亚布力—治山　｜　滨绥铁路历史线路核查',22)
for left,title in [(28,'1985 年　有位置线索的站点与隧道'),(456,'2026 年　现代铁路参照')]:
    label(left,384,title,15)
    c.setFillColor('#f1f4f2')
    c.rect(left,145,398,220,fill=1,stroke=0)
    c.setStrokeColor('#d2dcd8')
    c.setLineWidth(.4)
    for x in [128.6,128.8,129.0]:
        a,b=xy(x,44.78,left); c.line(a,b,a,365);label(a,134,f'{x:.1f}°E',8)
    for y in [44.8,44.9]:
        a,b=xy(128.57,y,left);c.line(a,b,left+398,b);label(a+2,b+2,f'{y:.1f}°N',8)
for feat in sorted(features('modern_rail'),key=lambda f:f['properties']['name']=='滨绥线'):
    name=feat['properties']['name']
    c.setStrokeColor('#376c87' if name=='滨绥线' else '#afb9b6'); c.setLineWidth(1 if name=='滨绥线' else .65)
    line(feat['geometry'],456)
for feat in features('historical_proxies'):
    g=feat['geometry'];c.setStrokeColor('#bd651c');c.setLineWidth(2);c.setDash(3,2);line(g,28);c.setDash()
portal = max([g['coordinates'][0],g['coordinates'][-1]],key=lambda pt:pt[1])
x,y=xy(*portal,28);label(x-74,y-14,'杜草 · 候选隧道北端',9,'#923e08')
for feat in features('station_candidates'):
    name=feat['properties']['name'];pt=feat['geometry']['coordinates']
    for left in (28,456):
        x,y=xy(*pt,left);c.setFillColor('#196852');c.circle(x,y,2.8,fill=1,stroke=0);label(x+4,y+4,name,10)
label(28,114,'绿点为现代同名候选。橙色虚线为有史料线索的隧道候选；其余历史线位待查。蓝线为现代滨绥线，灰线为其他或未命名轨道。',11)
packet=json.loads((out/'model_input.json').read_text())
for route,y in [('高岭子主线',89),('开道绕行线',70)]:
    label(28,y,route+'　'+' → '.join(r['name'] for r in packet if r['route']==route),12)
label(28,48,'来源：《黑龙江省志·铁路志》表2-3、2-4及第74–75页；《牡丹江铁路分局志》第76、837页。两侧范围与比例一致，北向上。',10)
label(28,28,'现代铁路几何 © OpenStreetMap contributors，2026-11-02 快照。图中候选点与隧道尚待独立历史图件定位。',10)
c.showPage();c.save()
