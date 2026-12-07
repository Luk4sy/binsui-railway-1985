"""Publish the full-line 1985 imagery audit and its viewable evidence."""
import html
import json
from itertools import combinations
from collections import Counter
import numpy as np
from PIL import Image
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform
from check_binsui_1985 import (OUT,RAW,ROOT,PILOT,REGION,TO_UTM,coord_geometry,csv_file,
                              grid_for,inputs,load_chip,read,write_json)
from fetch_landsat_rail_pilot import CATALOG, ITEM, scene_path

def pct(v):
    return "—" if v is None else f"{100*v:.0f}%"
def km_values(opt):
    return " / ".join("—" if n is None else f"{n:.2f}" for n in opt.get("lengths_km",[])) or "—"
def stamp(item):
    s=item.split("_")[3]
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"
def thresholds(k,b,o,hist,data):
    used=o["available"]
    length_ok=lambda x:abs(x-hist)<=min(.8,.08*hist)
    if not o["within_range"]:
        return ["两端直线距离已超过史料允许的里程"],"不合里程"
    if len(used)<2:
        return ["仅有一景能连续寻线" if used else "所选影像中未取得两端连续可读的路径"],"可读影像不足"
    issues=[]
    align=data["registration"][b]
    # Two image pixels form the line-agreement tolerance. Check geolocation for the dates actually compared.
    pairs=[align[f"{i}-{j}"] for i,j in combinations(used,2)]
    if any(r["patches"]<5 or r["median_m"]>30 or r["p90_m"]>60 for r in pairs):
        issues.append("影像之间的地物对齐检验不足")
    if not all(length_ok(o["lengths_km"][i]) for i in used):
        issues.append("各日期算出的长度未能同时对上史料")
    if o["overlap"]<.70:
        issues.append("不同日期走向分歧")
    if o["sides"]<.65:
        issues.append("铁路与两旁地物在影像上不易区分")
    if max(o["road"],o["water"])>=.50:
        issues.append("半数以上沿线像点也贴近道路或河流")
    if o["curve_points"]<10 or (o["curve_repeat"] or 0)<.70:
        issues.append("未能在不同日期辨出同一个弯道")
    regional=[c for c in data["controls"] if c["region"]==REGION[b] and c["usable"]>=2]
    local=[c for c in regional if c["block"]==b]
    control=bool(regional) and sum(c["passed"] for c in regional)>=max(2,len(regional)/2) and any(c["passed"] for c in local)
    connected=(o.get("rail_overlap") or 0)>=.70 and length_ok(o["rail_km"])
    remnant=(o.get("mapped_rail_share") or 0)>=.90 and o["max_unmapped_m"]<=240
    if not (connected or remnant or control) or (len(used)==2 and not ((connected or remnant) and control)):
        issues.append("已有轨迹或保留区段的盲测不足以佐证")
    independent=("独立连通铁路及里程吻合" if connected else "沿线已有铁路图形可交叉核查" if remnant else "该区域的保留区段盲测支持")
    return issues,independent
def decide(data,refs):
    decisions={}
    for k,m in data["measurements"].items():
        ids=k.split("+")
        name="、".join(refs[i]["properties"]["names"] for i in ids)
        hist=sum(refs[i]["properties"]["historical_km"] for i in ids)
        if k=="D07":
            decisions[k]=dict(status="隧道段待核",reason="杜草双隧道经过地下。1985 年地表影像只能检查进出口附近，不能区分当时使用的洞线。",idx=0,pass_=False)
            continue
        reasons=[thresholds(k,m["block"],o,hist,data) for o in m["options"]]
        for n,(issues,_) in enumerate(reasons):
            follow=data.get("matched",{}).get(f"{k}_{n}")
            topology=data.get("rail_check",{}).get(f"{k}_{n}")
            if topology and topology["supports"] and issues==["已有轨迹或保留区段的盲测不足以佐证"]:
                record=(f"独立沿连通铁路量得 {topology['track_km']:.2f} 公里，三景搜索线与其重合至少 {pct(min(topology['matches']))}")
                if follow:
                    record+=f"。同长度盲测通过 {follow['passed']}/{follow['total']}，保留为低置信推测"
                reasons[n]=([],record)
            elif follow and issues==["已有轨迹或保留区段的盲测不足以佐证"]:
                record=f"邻近区段同长度盲测通过 {follow['passed']}/{follow['total']}"
                if follow["supports"]:
                    reasons[n]=([],record)
                else:
                    reasons[n]=([record+"，尚缺独立佐证"],record)
        good=[i for i,r in enumerate(reasons) if not r[0]]
        def rank(i):
            o=m["options"][i]
            return (len(o["available"])>=2,not reasons[i][0],-len(reasons[i][0]),o.get("overlap") or 0)
        idx=max(range(len(reasons)),key=rank)
        issues,check=reasons[idx]; o=m["options"][idx]
        if len(ids)>1:
            mid=refs[ids[0]]["properties"]["names"].split("—")[1]
            status="中间站址待核"
            text=f"跨站搜索共 {hist:.1f} 公里。{mid}缺可定位的旧站址，两个站间区段无法分别落线。"
            text+=("影像测得 "+km_values(o)+" 公里。" if o["available"] else "")
        elif len(good)==1:
            status="影像支持的推测线"
            text=f"{len(o['available'])} 个日期的走向至少 {pct(o['overlap'])} 落在彼此 60 米内。影像测得 {km_values(o)} 公里，史料 {hist:.1f} 公里，{check}。"
        elif len(good)>1:
            status="候选站址难以区分";text="多个站址组合均符合影像和里程，尚无法确定应采用哪一组。"
        elif not any(a["within_range"] for a in m["options"]):
            status="站址与里程冲突"
            text=f"现有两端候选的最短直距 {min(a['chord_km']+a.get('retained_km',0) for a in m['options']):.2f} 公里，志书记载 {hist:g} 公里。这组站址无法同时满足史料。"
        elif k=="M29" and o.get("straight_overlap",0)>=.85:
            status="短缺口待核";text=f"已有旧轨迹约 {o['retained_km']:.2f} 公里，剩余两端直距 {o['chord_km']:.2f} 公里。直连也能复现所见走向，缺口形状还需核实。"
        elif len(o["available"])>=2 and (o.get("overlap") or 0)>=.70:
            status="影像线索待核";text="、".join(issues)+"。"
        else:
            status="影像未能补线";text="、".join(issues)+"。"
        decisions[k]=dict(status=status,reason=text,idx=idx,pass_=len(ids)==1 and len(good)==1,all_tests=reasons)
    # A promoted line cannot contradict the endpoint of an adjacent promotion.
    sites={}
    for k,d in decisions.items():
        if not d["pass_"]:
            continue
        m=data["measurements"][k]; a,b=m["options"][d["idx"]]["sites"]
        for s,coord in [(k,a),(refs[k]["properties"]["end"],b)]:
            sites.setdefault(s,[]).append((k,coord))
    for s,records in sites.items():
        if len(set(v for k,v in records))>1:
            for k,_ in records:
                decisions[k].update(pass_=False,status="相邻站址待核",reason="相邻两段采用的候选站址不同，站间线暂缓入图。")
    return decisions
def assemble(data,geo,refs):
    decisions=decide(data,refs)
    rows=[]; promotions=[]
    for k,m in data["measurements"].items():
        d=decisions[k];o=m["options"][d["idx"]]
        if d["pass_"]:
            l=next(f["geometry"] for f in geo if f["properties"].get("item")==m["items"][o["available"][0]]
                   and f["properties"]["job"]==k and f["properties"]["option"]==d["idx"])
            kept=next((f["geometry"] for f in geo if f["properties"]["job"]==k and f["properties"]["part"]=="已记载旧轨迹"),None)
            if kept:
                assert np.allclose(kept["coordinates"][-1],l["coordinates"][0],rtol=0,atol=1.e-6)
                l={"type":"LineString","coordinates":kept["coordinates"]+l["coordinates"][1:]}
            promotions.append(dict(type="Feature",properties=dict(id=k,name=refs[k]["properties"]["names"],status=d["status"],
                               confidence=("1985 年影像低置信推测" if "低置信" in d["reason"] else "1985 年影像推测"),
                               evidence_text=d["reason"],image_items=[m["items"][i] for i in o["available"]],station_ids=o["sites"]),geometry=l))
        for x in k.split("+"):
            f=refs[x]["properties"]
            dates=" / ".join(stamp(i) for i in m["items"])
            r={"编号":x,"区段":f["names"],"史料公里":f["historical_km"],"判定":d["status"],"依据":d["reason"],"影像日期":dates,
               "影像搜索范围":"跨站核查 "+k if "+" in k else "隧道口地表" if k=="D07" else "旧轨迹断点至车站" if k=="M29" else "两站之间",
               "比较的站址组合数":len(m["options"]),"实测长度公里（按日期）":km_values(o),"多日期最小重合":pct(o.get("overlap")),
               "沿线强于两侧":pct(o.get("sides")),"站表出处":f["source"],"原表格": " / ".join(f["source_cells"])}
            rows.append(r)
    rows.sort(key=lambda v:(v["编号"][0]!="M",v["编号"]))
    return decisions,rows,promotions

def scene_gallery(k,m,d,geometries,loaded,topology):
    from shapely import get_coordinates
    from shapely.ops import transform
    esc=html.escape
    block=m["block"];grid,size=grid_for(block)
    option=m["options"][d["idx"]]
    points=[Point(TO_UTM(*p)) for p in option["anchor_coords"]]
    layer=[f for f in geometries if f["properties"]["job"]==k and f["properties"]["option"]==d["idx"] and "item" in f["properties"]]
    paths={f["properties"]["item"]:transform(TO_UTM,shape(f["geometry"])) for f in layer}
    px=lambda x,y:(~grid)*(x,y)
    coords=list(points)+list(paths.values())
    # A common north-up extent across dates, preserving distance and aspect ratio.
    xy=np.concatenate([get_coordinates(g) for g in coords])
    x,y=px(xy[:,0],xy[:,1])
    w=max(60, np.ptp(x)+26, (np.ptp(y)+26)*1.72)
    h=w/1.72
    cx,cy=(x.max()+x.min())/2,(y.max()+y.min())/2
    left,top,right,bottom=map(int,[np.floor(cx-w/2),np.floor(cy-h/2),np.ceil(cx+w/2),np.ceil(cy+h/2)])
    width,height=right-left,bottom-top
    def display(g):
        xy=get_coordinates(g)
        xx,yy=px(xy[:,0],xy[:,1])
        return list(zip(xx-left,yy-top))
    cards=[]
    for i,item in enumerate(m["items"]):
        # PIL crop pads parts outside the original rectangular chip; grey denotes unavailable observations.
        image=loaded[i]
        panel=Image.new("RGB",(width,height),(90,96,97))
        sx,sy,ex,ey=max(0,left),max(0,top),min(image.width,right),min(image.height,bottom)
        if ex>sx and ey>sy:
            panel.paste(image.crop((sx,sy,ex,ey)),(sx-left,sy-top))
        filename=k.replace("+","-")+"_"+item.split("_")[3]+".jpg"
        panel.save(OUT/"影像窗口"/filename,quality=92,subsampling=0)
        path=paths.get(item)
        curves=""
        if path is not None:
            xy=" ".join(f"{px:.1f},{py:.1f}" for px,py in display(path))
            curves=f'<polyline points="{xy}" fill="none" stroke="#422618" stroke-width="4" vector-effect="non-scaling-stroke"/><polyline points="{xy}" fill="none" stroke="#ffc96c" stroke-width="2" vector-effect="non-scaling-stroke"/>'
        reference=""
        if topology and topology.get("geometry"):
            reference_path=transform(TO_UTM,shape(topology["geometry"]))
            xy=" ".join(f"{tx:.1f},{ty:.1f}" for tx,ty in display(reference_path))
            reference=f'<polyline class="reference" points="{xy}" fill="none" stroke="#00ccf0" stroke-width="2.3" stroke-dasharray="5 5" vector-effect="non-scaling-stroke"/>'
        ends=""
        for j,pt in enumerate(points):
            xx,yy=display(pt)[0]
            ends+=f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="{max(1.8,width*.009):.1f}" fill="{["#f0eedd","#64dae0"][j]}" stroke="#133c41" stroke-width="1.3" vector-effect="non-scaling-stroke"/>'
        caption=stamp(item)
        if k=="D07":
            caption+=" · 地表"
        elif path is None:
            caption+=" · 未连通"
        cards.append(f'<figure><div class="pic"><img loading="lazy" src="影像窗口/{filename}" alt="{esc(block)} {stamp(item)} 真彩色" width="{width}" height="{height}"><svg viewBox="0 0 {width} {height}" aria-hidden="true"><g class="tracks">{curves}</g>{reference}{ends}</svg></div><figcaption><a href="{CATALOG+item}">{caption}</a></figcaption></figure>')
    return "".join(cards)

def display_rgb(bands,valid):
    pixels=[]
    for n in (2,1,0):
        b=bands[n]
        lo,hi=np.percentile(b[valid],(1,99))
        pixels.append(np.uint8(np.clip((b-lo)/max(hi-lo,1e-6),0,1)**.8*255))
    rgb=np.stack(pixels,axis=-1)
    rgb[~valid]=[90,96,97]
    return Image.fromarray(rgb)

def write_report(data,geo,refs,decisions,rows,promotions):
    (OUT/"影像窗口").mkdir(exist_ok=True)
    cards=[];summary=[];sources=[]
    for r in rows:
        ident=r["编号"]
        summary.append('<tr><td><a href="#s-'+ident+'">'+r["区段"]+'</a></td><td>'+str(r["史料公里"])+'</td><td>'+r["判定"]+'</td></tr>')
    for b,items in data["items"].items():
        loaded=[display_rgb(*load_chip(b,i)) for i in items]
        for i,item in enumerate(items):
            manifest=scene_path(ITEM).with_suffix(".source.json") if item==ITEM else (RAW/b/(item+".tif")).with_suffix(".source.json")
            meta=read(manifest)
            sources.append(dict(区域=b,日期=stamp(item),场景=item,实算窗口有效比例=data["clear"][b][i],
                                产品级别=meta["tier"],像元米=meta["gsd_m"],官方目录=meta["stac"],原始裁片SHA256=meta["sha256"]))
        for k,m in data["measurements"].items():
            if m["block"]!=b:
                continue
            d=decisions[k];o=m["options"][d["idx"]]
            names=[refs[q]["properties"]["names"] for q in k.split("+")]
            anchors="".join('<i id="s-'+q+'"></i>' for q in k.split("+"))
            title=names[0] if len(names)==1 else names[0]+"—"+names[1].split("—")[-1]
            topology=data.get("rail_check",{}).get(f"{k}_{d['idx']}")
            gallery=scene_gallery(k,m,d,geo,loaded,topology)
            hist=sum(refs[i]["properties"]["historical_km"] for i in k.split("+"))
            detail_note=""
            if topology and topology.get("track_km"):
                baseline=topology.get("baseline_shortest_km")
                detail_note=(f'<p>完整铁路图形的 UTM 实测为 {topology["track_km"]:.3f} 公里，WGS84 椭球复算为 {topology["ellipsoid_km"]:.3f} 公里。'
                             f'原 GIS 表记为 {baseline:.3f} 公里。与志书里程刚好在 8% 判断边界附近，独立对照主要支持弯道的位置。'
                             '<a href="独立铁路图形核查.json">查看线路来源与逐日比较</a>。</p>')
            cases=[]
            for idx,opt in enumerate(m["options"]):
                name="—".join(opt["names"])
                if k=="D07":
                    text="。".join(stamp(items[j])+" 两端可读 "+" / ".join("是" if v else "否" for v in clear)
                                    for j,clear in enumerate(opt["portal_clear"]))
                else:
                    checks=d["all_tests"][idx]
                    text=("、".join(checks[0]) if checks[0] else checks[1])+"。"
                cases.append(f'<tr><td>{html.escape(name)}</td><td>{km_values(opt)}</td><td>{pct(opt.get("overlap"))}</td><td>{html.escape(text)}</td></tr>')
            metric=(f'史料 {hist:g} 公里。图中依次为白色起点、青色终点。'
                    if k!="M29" else f'史料 {hist:g} 公里。图中放大显示约 {o["chord_km"]:.2f} 公里的缺口。')
            route_label="开道绕行线" if k.startswith("D") else "滨绥主线"
            cards.append(f'<article>{anchors}<h3>{title}</h3><p class="stat">{d["status"]}　·　{route_label}</p><p>{html.escape(d["reason"])}</p><div class="gallery">{gallery}</div><p class="minor">{metric}</p>'
                         '<details><summary>站址组合与逐日里程</summary><div class="scroll"><table><thead><tr><th>两端地点</th><th>按上图日期排列，公里</th><th>最小重合</th><th>核查记录</th></tr></thead><tbody>'
                         +"".join(cases)+'</tbody></table></div>'+detail_note+'</details><a class="back" href="#index">回到区段目录 ↑</a></article>')
    csv_file(OUT/"影像来源.csv",sources)
    control_rows=[]
    for c in data["controls"]:
        control_rows.append({"区段":c["name"],"编号":c["id"],"区域":c["block"],"参考长度公里":c["ref_km"],
                             "日期":" / ".join(map(stamp,c["items"])),"各日期重合":" / ".join(pct(m) for m in c["matches"]),
                             "端点直连重合":pct(c["straight"]),"可测日期数":c["usable"],"盲测通过":int(c["passed"])})
    csv_file(OUT/"已知区段盲测.csv",control_rows)
    total=len(control_rows);tested=sum(c["usable"]>=2 for c in data["controls"]);passes=sum(c["passed"] for c in data["controls"])
    num=len(promotions);left=len(rows)-num
    ids={s["场景"] for s in sources}
    learned={j for t in data["training"] if t["rail"] for j in t["ids"]}
    css="""*{box-sizing:border-box}body{background:#f4f3ec;color:#233a34;margin:0;font:16px/1.62 system-ui,sans-serif}main{max-width:1110px;margin:auto;padding:28px 4vw 70px}h1,h2,h3{font-family:"Songti SC",serif;line-height:1.23}h1{font-size:clamp(30px,5vw,51px);margin:22px 0 8px}h2{font-size:26px;margin:28px 0 12px}h3{margin:0;font-size:24px}a{color:#15594c}article{background:#fffef8;border:1px solid #d0d4c6;padding:18px;margin:16px 0;border-radius:4px}article i{display:block;scroll-margin:16px}nav,.links{display:flex;gap:1em;flex-wrap:wrap}.stat{color:#64364b;font-weight:650;margin:.35em 0}.minor,figcaption,.back{font-size:13px}.gallery{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}figure{margin:0}.pic{position:relative}.pic img,.pic svg{width:100%;height:auto;display:block}.pic svg{position:absolute;left:0;top:0}.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{text-align:left;border-bottom:1px solid #dadcd1;padding:4px 8px;vertical-align:top}th{font-size:14px}details{margin:8px 0}summary,.switch{cursor:pointer}.hidden-lines .tracks,body:not(.show-reference) .reference{display:none}.switch{position:sticky;top:3px;z-index:2;width:fit-content;padding:5px 12px;background:#fffef8;border:1px solid #8c9a8a;display:block;border-radius:3px}.back{display:inline-block;margin-top:8px}@media(max-width:680px){.gallery{grid-template-columns:1fr}main{padding-inline:4vw}.pic{max-width:480px}td,th{padding:4px}.scroll table{min-width:460px}}"""
    follow_link='<a href="同长度盲测.csv">同长度弯道盲测</a>' if data.get("matched") else ""
    page=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>滨绥线 · 25 段影像核查</title><style>{css}</style><main>
<nav><a href="../全线车站总览.html">← 滨绥线全线图</a><a href="../yabuli_zhishan/1985影像寻线/影像寻线对照.html">亚布力—石头河子三景证据</a></nav>
<h1>1985 年影像里的滨绥线</h1><p>{len(rows)} 个待核区段，本轮补画 <b>{num}</b> 段，<b>{left}</b> 段继续待核。此前已入图的亚布力—石头河子另计。</p>
<div class="links"><a href="25段影像核查.csv">下载逐段核查表</a><a href="影像来源.csv">影像来源</a><a href="已知区段盲测.csv">已知区段盲测</a>{follow_link}<a href="新增影像推测区段.geojson">本轮入图线位</a></div>
<details><summary>如何从影像中找线</summary><p>在 {len(learned)} 段有轨迹参照的铁路上训练随机森林。用不同日期的反射率和纹理分别寻找两端之间像铁路的连续走向。模型只看到 1985 年像元和两个端点。独立检查各日期的线形、弯道和里程，并与道路、河流、已有铁路图形及保留区段比对。地表产品来自 {len(ids)} 景 Landsat 5 TM，每个核查区域取三个不同日期，原始反射率像元为 30 米。</p>
<p>{total} 个未参加训练的区段用于盲测。{tested} 个在至少两景上可连通，其中 {passes} 个在各可用日期均有至少 70% 的路线位于参考轨迹 60 米以内。参考轨迹来自已有 GIS 推断。这个检验衡量复现参考线的能力，无法直接量出 1985 年站址的真实误差。</p>
<p>入图需要多日期双向重合至少 70%，侧向检验至少 65%，史料里程偏差在 8% 且 0.8 公里以内，弯道可重复，地物配准合格。另查保留段表现或已有铁路几何。地下隧道和缺失站址单列。<a href="寻线试验.json">查看逐项数值</a>。</p></details>
<h2 id="index">逐段结果</h2><table><thead><tr><th>站间区段</th><th>志书公里</th><th>结果</th></tr></thead><tbody>{"".join(summary)}</tbody></table>
<h2>查看原始影像与搜索路径</h2><p>每组图片使用同一范围，北向上。灰色为云、雪、阴影或无有效观测。金线是该日期的搜索结果，点开站名可检查其是否达到入图条件。</p>
<label class="switch"><input id="lines" type="checkbox" checked> 叠加影像搜索路径</label><label><input id="reference" type="checkbox"> 叠加筒子沟—开道独立铁路参照（青色虚线）</label>
{"".join(cards)}<p>历史里程引自《黑龙江省志·铁路志》表 2-3、2-4。影像来自 USGS Landsat Collection 2，由 Microsoft Planetary Computer 提供。铁路、道路和河流参照来自 © OpenStreetMap contributors / Geofabrik。</p></main>
<script>document.getElementById("lines").onchange=e=>document.body.classList.toggle("hidden-lines",!e.target.checked);document.getElementById("reference").onchange=e=>document.body.classList.toggle("show-reference",e.target.checked);</script></html>'''
    (OUT/"核查结果.html").write_text(page)
    write_json(OUT/"结果摘要.json",dict(scanned=len(rows),promoted=[f["properties"]["id"] for f in promotions],
                retained=left,results=dict(Counter(r["判定"] for r in rows)),scenes=len(ids),blocks=len(data["items"]),
                controls=total,testable_controls=tested,passed_controls=passes,training_segments=sorted(learned)))
def main():
    data=read(OUT/"寻线试验.json")
    if (OUT/"同长度盲测.json").exists():
        data["matched"]=read(OUT/"同长度盲测.json")
    if (OUT/"独立铁路图形核查.json").exists():
        data["rail_check"]=read(OUT/"独立铁路图形核查.json")
    geo=read(OUT/"仅供核查的影像路径.geojson")["features"]
    refs=inputs()[0]
    decisions,rows,promotions=assemble(data,geo,refs)
    assert len(rows)==len({r["编号"] for r in rows})==25
    csv_file(OUT/"25段影像核查.csv",rows)
    write_json(OUT/"新增影像推测区段.geojson",dict(type="FeatureCollection",features=promotions))
    write_report(data,geo,refs,decisions,rows,promotions)
    print((OUT/"结果摘要.json").read_text(),flush=True)
if __name__=="__main__":
    main()
