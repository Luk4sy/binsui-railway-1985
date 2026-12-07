// The pilot covers Heilongjiang. Keep project geometries in WGS84; convert only
// the Tencent display coordinates using the standard approximate GCJ-02 offset.
function qqPosition(lon, lat) {
    const x=lon-105, y=lat-35, pi=Math.PI, sin=Math.sin;
    const wave=(v,a,b)=>2*(a*sin(v*pi)+b*sin(v*pi/3))/3;
    const common=2*(20*sin(6*x*pi)+20*sin(2*x*pi))/3;
    const dy=-100+2*x+3*y+.2*y*y+.1*x*y+.2*Math.sqrt(Math.abs(x))+common+
        wave(y,20,40)+2*(160*sin(y*pi/12)+320*sin(y*pi/30))/3;
    const dx=300+x+2*y+.1*x*x+.1*x*y+.1*Math.sqrt(Math.abs(x))+common+
        wave(x,20,40)+2*(150*sin(x*pi/12)+300*sin(x*pi/30))/3;
    const rad=lat*pi/180, e2=.006693421622965943, a=6378245;
    const m=1-e2*sin(rad)**2;
    return new TMap.LatLng(lat+dy*180*m**1.5/(a*(1-e2)*pi),
        lon+dx*180*Math.sqrt(m)/(a*Math.cos(rad)*pi));
}
const streetButton=document.querySelector('#street'),stack=document.querySelector('#right-stack');
const baseNote=document.querySelector('#basenote');
let qq=null, street=false, generation=0, frame=0, sdkPromise=null;
function disableStreet(){
    generation++;street=false;stack.classList.remove('street');
    streetButton.setAttribute('aria-pressed','false');streetButton.textContent='腾讯街道图';
}
function camera(){
    const c=maps[1].getCenter();
    if(maps[1].options.crs===L.CRS.EPSG3857)return {center:qqPosition(c.lng,c.lat),zoom:maps[1].getZoom()};
    const lon=west+c.lng/d.meters[0],lat=south+c.lat/d.meters[1];
    const zoom=Math.log2(156543.033928*Math.cos(lat*Math.PI/180))+maps[1].getZoom();
    return {center:qqPosition(lon,lat),zoom};
}
function positionStreet(){
    cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>{if(!street||!qq)return;
        const v=camera();qq.setZoom(v.zoom);qq.setCenter(v.center);
    });
}
maps[1].on('move resize',positionStreet);
function loadSdk(){
    if(window.TMap?.Map)return Promise.resolve();
    if(sdkPromise)return sdkPromise;
    let src='/tencent-sdk.js';
    if(location.protocol==='file:' || location.port!=='8776'){
        const k=prompt('输入腾讯地图浏览器 Key，仅用于本次页面。');
        if(!k)throw new Error('已取消加载。');
        src='https://map.qq.com/api/gljs?v=1.exp&key='+encodeURIComponent(k.trim());
    }
    sdkPromise=new Promise((resolve,reject)=>{
        const s=document.createElement('script'),timer=setTimeout(()=>reject(new Error('腾讯地图加载超时。')),18000);
        s.onload=()=>{clearTimeout(timer);window.TMap?.Map?resolve():reject(new Error('腾讯 SDK 未就绪。'))};
        s.onerror=()=>{clearTimeout(timer);reject(new Error('无法连接腾讯地图。'))};
        s.src=src;document.head.append(s);
    }).catch(e=>{sdkPromise=null;throw e});
    return sdkPromise;
}
function createStreet(){
    qq=new TMap.Map(document.querySelector('#qqmap'),{...camera(),pitch:0,rotation:0,showControl:false});
    const geometries=[];
    for(const f of d.modern){
        const parts=f.geometry.type==='LineString'?[f.geometry.coordinates]:f.geometry.coordinates;
        for(const part of parts)geometries.push({id:String(geometries.length),styleId:rail(f)?'binsui':'other',paths:part.map(p=>qqPosition(...p))});
    }
    new TMap.MultiPolyline({map:qq,styles:{binsui:new TMap.PolylineStyle({color:'#087a73',width:4}),other:new TMap.PolylineStyle({color:'#80887c',width:2})},geometries});
    new TMap.MultiLabel({map:qq,styles:{station:new TMap.LabelStyle({color:'#165e56',size:14,haloColor:'#ffffff',haloWidth:2})},geometries:d.stations.map(f=>({id:f.properties.osm_id,styleId:'station',position:qqPosition(...f.geometry.coordinates),content:'● '+f.properties.name}))});
}
streetButton.onclick=async()=>{
    if(street){setBase(document.querySelector('#hd')?.getAttribute('aria-pressed')==='true'?2:document.querySelector('#sat').getAttribute('aria-pressed')==='true'?1:0);return}
    const request=++generation;streetButton.textContent='加载中…';
    try{await loadSdk();if(request!==generation)return;
        stack.classList.add('street');if(!qq)createStreet();
        street=true;positionStreet();streetButton.textContent='腾讯街道图';streetButton.setAttribute('aria-pressed','true');
        baseNote.textContent='右侧为腾讯在线街道图，铁路覆盖层为 2026-11-02 OSM 快照。';
    }catch(e){if(request!==generation)return;disableStreet();baseNote.textContent='腾讯街道图未启用。'+e.message}
};
