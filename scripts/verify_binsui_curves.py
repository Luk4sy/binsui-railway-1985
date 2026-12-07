"""Check otherwise qualifying image-only curves on nearby withheld controls trimmed to the same length."""
from shapely.geometry import LineString,Point
from shapely.ops import substring
from check_binsui_1985 import (OUT,ROOT,GROUPS,BLOCKS,read,write_json,csv_file,inputs,jobs_for,distractors,
                          train,load_chip,predict,grid_for,geometry,trace_checked,match)
from publish_binsui_1985 import thresholds,pct,stamp

def main():
    data=read(OUT/"寻线试验.json")
    refs,sta,reviews,rail=inputs()
    jobs={b:jobs_for(b,refs,sta,reviews,rail) for b in GROUPS}
    nearby={b:distractors(BLOCKS[b]) for b in GROUPS}
    forest,_=train(refs,jobs,data["items"],nearby)
    results={}; table=[]
    for k,m in data["measurements"].items():
        if "+" in k or k=="D07":
            continue
        b=m["block"]
        todo=[]
        for n,o in enumerate(m["options"]):
            issues,_=thresholds(k,b,o,refs[k]["properties"]["historical_km"],data)
            if len(o["available"])==3 and issues==["已有轨迹或保留区段的盲测不足以佐证"]:
                todo.append(n)
        if not todo:
            continue
        grid,_=grid_for(b)
        scores=[predict(forest,*load_chip(b,item)) for item in m["items"]]
        for n in todo:
            opt=m["options"][n]
            length=1000*(refs[k]["properties"]["historical_km"]-opt["retained_km"])
            controls=[]
            for c in GROUPS[b][1]:
                ref=geometry(refs[c])
                if ref.length<length: 
                    continue
                held=substring(ref,(ref.length-length)/2,(ref.length+length)/2)
                a,e=Point(held.coords[0]),Point(held.coords[-1])
                lines=[trace_checked(a,e,s,grid) for s in scores]
                hits=[round(match(path,held),4) if path is not None else None for path in lines]
                straight=round(match(LineString([a,e]),held),4)
                usable=[v for v in hits if v is not None]
                passed=len(usable)>=2 and min(usable)>=.70
                controls.append(dict(id=c,matches=hits,straight=straight,passed=passed))
                table.append({"复核目标":k,"站址组合":n+1,"保留区段":refs[c]["properties"]["names"],"编号":c,"检验公里":round(length/1000,3),
                              "日期":" / ".join(stamp(i) for i in m["items"]),"搜索结果与参考重合":" / ".join(pct(v) for v in hits),
                              "直连重合":pct(straight),"通过":int(passed)})
            passed=[c for c in controls if c["passed"]]
            accepted=(len(passed)>=max(3,len(controls)/2) and any(c["id"][0]==k[0] for c in passed)
                      and any(c["straight"]<.70 for c in passed))
            results[f"{k}_{n}"]=dict(controls=controls,km=length/1000,passed=len(passed),total=len(controls),supports=accepted)
    write_json(OUT/"同长度盲测.json",results)
    if table: csv_file(OUT/"同长度盲测.csv",table)
    print(results,flush=True)
if __name__=="__main__":
    main()
