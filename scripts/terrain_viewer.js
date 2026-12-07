'use strict';
const data = JSON.parse(document.getElementById('geodata').textContent);
const $ = id => document.getElementById(id);
const main = document.querySelector('main');
const root = main.dataset.root;
const tileRoot = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer';
const toRad = Math.PI / 180;
const worldKm = 40075.016686 * Math.cos(45 * toRad);
const mercX = lon => (lon + 180) / 360;
const mercZ = lat => (1 - Math.asinh(Math.tan(lat * toRad)) / Math.PI) / 2;
const originX = mercX(128.8), originZ = mercZ(45.0);
const project = ([lon,lat]) => [(mercX(lon)-originX)*worldKm, (mercZ(lat)-originZ)*worldKm];
const clip = (a,lo,hi) => Math.max(lo,Math.min(hi,a));
function box(x,z,e,s){return {x,z,w:e-x,h:s-z}}
function geographic([w,s,e,n]){
    const [x,z]=project([w,n]), [xr,zb]=project([e,s]);
    return box(x,z,xr,zb);
}
function extent(points) {
    let l=Infinity,t=Infinity,r=-Infinity,b=-Infinity;
    for(const [x,z] of points){l=Math.min(l,x);t=Math.min(t,z);r=Math.max(r,x);b=Math.max(b,z)}
    return box(l,t,r,b);
}
function intersection(a,b) {
    const q=box(Math.max(a.x,b.x),Math.max(a.z,b.z),Math.min(a.x+a.w,b.x+b.w),Math.min(a.z+a.h,b.z+b.h));
    return q.w>0 && q.h>0 ? q : null;
}
function contains(b,x,z){return x>=b.x && z>=b.z && x<=b.x+b.w && z<=b.z+b.h}
function inflate(b,n){return box(b.x-n,b.z-n,b.x+b.w+n,b.z+b.h+n)}
function canvas(w,h){const c=document.createElement('canvas');c.width=w;c.height=h;return c}
async function photo(uri){const img=new Image();img.src=uri;await img.decode();return img}

const full=geographic(data.grids[0].bounds), pilot=geographic(data.grids[1].bounds);
const sections=new Map(data.sections.map(s=>[s.id,s]));
const sites=new Map(data.sites.map(s=>[s.id,s]));
function line(coords,kind){const points=coords.map(project);return {points,bounds:extent(points),kind}}
const lines=[
    ...data.modern.map(c=>line(c,'modern')),
    ...data.sections.filter(s=>s.coords.length).map(s=>({...line(s.coords,s.tier),id:s.id})),
    ...data.tunnels.map(c=>line(c,'tunnels'))
];
const toggles={modern:'modern',ordered:'historical',pair:'historical',imagery:'imagery',tunnels:'tunnels'};
const colors={modern:'#65eddf',ordered:'#e7baff',pair:'#e7baff',imagery:'#ff819c',tunnels:'#ffbb6b'};
const groups=new Map();
for(const s of data.sections){
    if(!groups.has(s.route)){
        const group=document.createElement('optgroup');
        group.label=s.route==='main'?'哈尔滨—绥芬河主线':'开道绕行线';
        $('segment').append(group);groups.set(s.route,group);
    }
    groups.get(s.route).append(new Option(s.name+' · '+s.label,s.id));
}
const total=data.sections.length, drawn=data.sections.filter(s=>s.coords.length).length;
let selected='', picked='', domain=full, currentMode='full', cam, renderer, scene, controls, land, baseMesh, walls, detailMesh;
let gridSources=[],photos=[],baseTexture,baseMat,detailMat,atlas=null, framePending=false, timer=0, redrawTimer=0;
const tileCache=new Map(), pending=new Map(), bad=new Map();
const tags=[], tmpVector=new THREE.Vector3();
const patchUV={value:new THREE.Vector4(-10,-10,.01,.01)},cutUV={value:new THREE.Vector4(-10,-10,0,0)},patchMap={value:null};
const overview=canvas(1,1);
const factor=()=>Number($('factor').value);
const tierKind={ordered:'沿轨推测',pair:'沿轨推测',imagery:'1985 年影像推测',unresolved:'待核 · 保留缺口'};
function reveal(kind){$('info-kind').textContent=kind;$('info').hidden=false}
function conceal(){$('info').hidden=true;tags.forEach(t=>t.el.classList.remove('on'))}
function link(label,url){
    const a=document.createElement('a');a.textContent=label;a.href=url;
    $('links').append(a);
}
function sectionInfo(s){
    $('info-kind').textContent='区段 · '+(tierKind[s.tier]||s.label);
    $('place').textContent=s.name+'　'+s.km+' 公里';
    $('note').textContent=s.label+'。'+s.note;
    $('links').replaceChildren();
    link('在 2D 对比图查看',root+'全线车站总览.html#'+s.id);
    if(s.proof)link('查看核查依据',root+s.proof);
}
function overviewInfo(mode){
    $('links').replaceChildren();$('info-kind').textContent=mode==='full'?'全线':'局部视角';
    if(mode==='bend'){sectionInfo(sections.get('M26'));return}
    if(mode==='tunnel'){
        $('place').textContent='杜草双隧道';$('note').textContent='橙色虚线显示两条候选洞线的地表投影。杜草—治山的 1985 年洞线仍待核。';
        link('查看隧道段核查',root+'全线1985影像核查/核查结果.html#s-D07');return;
    }
    if(mode==='pilot'){
        $('place').textContent='亚布力—治山';
        $('note').textContent='这里可以对照高岭子旧线、开道绕行线和两段有 1985 年影像支持的走向。';
        link('1985 年与现代影像对照',root+'yabuli_zhishan/1985卫星影像对照.html');return;
    }
    $('place').textContent='哈尔滨—绥芬河';
    $('note').textContent='主线和开道绕行线共 '+total+' 个站间区段。已绘 '+drawn+' 段，其余 '+(total-drawn)+' 段保留空缺。';
    link('查看逐段记录',root+'全线区段重建核查.csv');
}
async function readGrid(r){
    const img=await photo(r.uri), c=canvas(img.width,img.height);
    const ctx=c.getContext('2d',{willReadFrequently:true});ctx.drawImage(img,0,0);
    const rgba=ctx.getImageData(0,0,c.width,c.height).data, values=new Int16Array(c.width*c.height);
    for(let i=0;i<values.length;i++)values[i]=rgba[4*i]*256+rgba[4*i+1]-100;
    return {b:geographic(r.bounds),nx:c.width,ny:c.height,values};
}
function sampleGrid(g,x,z){
    const i=clip((x-g.b.x)/g.b.w*(g.nx-1),0,g.nx-1), j=clip((z-g.b.z)/g.b.h*(g.ny-1),0,g.ny-1);
    const col=Math.min(Math.floor(i),g.nx-2),row=Math.min(Math.floor(j),g.ny-2);
    const k=row*g.nx+col,u=i-col,v=j-row,a=g.values;
    return (1-v)*((1-u)*a[k]+u*a[k+1])+v*((1-u)*a[k+g.nx]+u*a[k+g.nx+1]);
}
function height(x,z){
    let y=sampleGrid(gridSources[0],x,z);
    if(contains(pilot,x,z)){
        const edge=Math.min(x-pilot.x,pilot.x+pilot.w-x,z-pilot.z,pilot.z+pilot.h-z);
        y+=(sampleGrid(gridSources[1],x,z)-y)*clip(edge/.18,0,1);
    }
    return y/1000;
}
function meshGeometry(r,maxX,maxZ,floorStep){
    const step=Math.max(floorStep,r.w/maxX,r.h/maxZ);
    const nx=Math.max(3,Math.ceil(r.w/step)),nz=Math.max(3,Math.ceil(r.h/step));
    const geo=new THREE.PlaneGeometry(r.w,r.h,nx,nz);geo.rotateX(-Math.PI/2);
    const p=geo.attributes.position, uv=geo.attributes.uv;
    for(let i=0;i<p.count;i++){
        const x=p.getX(i)+r.x+r.w/2,z=p.getZ(i)+r.z+r.h/2;
        p.setXYZ(i,x,height(x,z),z);uv.setXY(i,(x-domain.x)/domain.w,1-(z-domain.z)/domain.h);
    }
    geo.computeVertexNormals();geo.computeBoundingSphere();return geo;
}
function sideGeometry(geo){
    const p=geo.attributes.position,nx=geo.parameters.widthSegments+1,nz=geo.parameters.heightSegments+1,boundary=[];
    for(let i=0;i<nx;i++)boundary.push(i);
    for(let j=1;j<nz;j++)boundary.push(j*nx+nx-1);
    for(let i=nx-2;i>=0;i--)boundary.push((nz-1)*nx+i);
    for(let j=nz-2;j>0;j--)boundary.push(j*nx);
    const face=[];
    for(let i=0;i<boundary.length;i++){
        const a=boundary[i],b=boundary[(i+1)%boundary.length];
        const A=[p.getX(a),p.getY(a),p.getZ(a)],B=[p.getX(b),p.getY(b),p.getZ(b)];
        const C=[B[0],-.06,B[2]],D=[A[0],-.06,A[2]];
        face.push(...A,...B,...C,...A,...C,...D);
    }
    const sides=new THREE.BufferGeometry();
    sides.setAttribute('position',new THREE.Float32BufferAttribute(face,3));return sides;
}
function texture(c){
    const t=new THREE.CanvasTexture(c);t.encoding=THREE.sRGBEncoding;
    t.anisotropy=Math.min(8,renderer.capabilities.getMaxAnisotropy());
    t.generateMipmaps=false;t.minFilter=THREE.LinearFilter;return t;
}
function terrainMaterial(isBase){
    const mat=new THREE.MeshLambertMaterial({map:baseTexture});
    mat.customProgramCacheKey=()=>isBase?'binsui-base':'binsui-close';
    mat.onBeforeCompile=shader=>{
        Object.assign(shader.uniforms,{patchUV,patchMap,cutUV});
        shader.fragmentShader='uniform vec4 patchUV; uniform vec4 cutUV; uniform sampler2D patchMap;\n'+shader.fragmentShader;
        const cut=isBase?'if(all(greaterThan(vUv,cutUV.xy)) && all(lessThan(vUv,cutUV.xy+cutUV.zw))) discard;':'';
        shader.fragmentShader=shader.fragmentShader.replace('#include <map_fragment>',
            '#ifdef USE_MAP\n'+cut+'\nvec2 detailUv=(vUv-patchUV.xy)/patchUV.zw;\n'+
            'vec4 colorSample=texture2D(map,vUv);\n'+
            'if(all(greaterThanEqual(detailUv,vec2(0.0))) && all(lessThanEqual(detailUv,vec2(1.0)))) colorSample=texture2D(patchMap,detailUv);\n'+
            'diffuseColor *= mapTexelToLinear(colorSample);\n#endif');
    };
    return mat;
}
function uvBox(v,r){
    v.set((r.x-domain.x)/domain.w,1-(r.z+r.h-domain.z)/domain.h,r.w/domain.w,r.h/domain.h);
}
function clearDetail(){
    if(detailMesh){land.remove(detailMesh);detailMesh.geometry.dispose();detailMesh=null}
    cutUV.value.set(-10,-10,0,0);
}
function changeDomain(r){
    if(r===domain && baseMesh)return;
    domain=r;clearDetail();
    if(baseMesh){land.remove(baseMesh,walls);baseMesh.geometry.dispose();walls.geometry.dispose();walls.material.dispose()}
    const g=meshGeometry(domain,390,225,.030);
    baseMesh=new THREE.Mesh(g,baseMat);land.add(baseMesh);
    walls=new THREE.Mesh(sideGeometry(g),new THREE.MeshBasicMaterial({color:0x61715b,side:THREE.DoubleSide}));land.add(walls);
    controls.maxDistance=Math.max(65,domain.w*3.4,domain.h*3.4);
}
function paste(ctx,r,im,b){
    if(!intersection(r,b))return;
    ctx.drawImage(im,(b.x-r.x)/r.w*ctx.canvas.width,(b.z-r.z)/r.h*ctx.canvas.height,
                  b.w/r.w*ctx.canvas.width,b.h/r.h*ctx.canvas.height);
}
function background(c,r){
    const ctx=c.getContext('2d');
    ctx.fillStyle=$('base').value==='historic'?'#767c70':'#b2bea1';ctx.fillRect(0,0,c.width,c.height);
    if($('base').value==='relief')return;
    if($('base').value==='historic'){paste(ctx,r,photos[2].img,photos[2].b);return}
    for(const ph of photos.slice(0,2))paste(ctx,r,ph.img,ph.b);
}
function tracks(c,r,pen){
    const ctx=c.getContext('2d'),sx=c.width/r.w,sy=c.height/r.h;
    ctx.lineJoin='round';ctx.lineCap='round';
    const chosen=lines.find(part=>part.id && part.id===selected && $(toggles[part.kind]).checked);
    if(chosen && intersection(inflate(chosen.bounds,.018),r)){
        ctx.beginPath();
        chosen.points.forEach(([x,z],i)=>{const px=(x-r.x)*sx,py=(z-r.z)*sy;if(i===0)ctx.moveTo(px,py);else ctx.lineTo(px,py)});
        ctx.setLineDash([]);ctx.strokeStyle='rgba(255,209,102,.85)';ctx.lineWidth=pen*4.2;ctx.stroke();
    }
    for(const part of lines){
        if(!$(toggles[part.kind]).checked || !intersection(inflate(part.bounds,.018),r))continue;
        ctx.beginPath();
        part.points.forEach(([x,z],i)=>{const px=(x-r.x)*sx,py=(z-r.z)*sy;if(i===0)ctx.moveTo(px,py);else ctx.lineTo(px,py)});
        const dash=part.kind==='imagery'?[pen*3.4,pen*2.1]:part.kind==='tunnels'?[pen*3,pen*2]:
                   part.kind==='pair'?[pen*5,pen*2.3]:[];
        ctx.setLineDash(dash);ctx.strokeStyle='#24342f';ctx.lineWidth=pen*(part.kind==='modern'?1.38:1.68);ctx.stroke();
        ctx.strokeStyle=colors[part.kind];ctx.lineWidth=pen*(part.kind==='modern'?.72:1);ctx.stroke();
    }
    ctx.setLineDash([]);
}
function paintOverview(){
    const major=1600;
    overview.width=Math.round(major*Math.min(1,domain.w/domain.h));
    overview.height=Math.round(major*Math.min(1,domain.h/domain.w));
    background(overview,domain);tracks(overview,domain,4.4);baseTexture.needsUpdate=true;
}
function screenGroundBounds(){
    const result=[[controls.target.x,controls.target.z]];
    const ray=new THREE.Vector3();
    cam.updateMatrixWorld();
    for(const x of [-1,-.5,0,.5,1])for(const y of [-1,-.5,0,.5,1]){
        ray.set(x,y,.2).unproject(cam).sub(cam.position).normalize();
        if(ray.y>=-.01)continue;
        const end=Math.min(cam.far,(cam.position.y-.04*factor())/-ray.y);
        if(end<=0)continue;
        const at=t=>cam.position.y+t*ray.y-factor()*height(cam.position.x+t*ray.x,cam.position.z+t*ray.z);
        let near=0,far=end;
        for(let j=1;j<=16;j++){
            const t=end*j/16;
            if(at(t)<=0){far=t;break}
            near=t;
        }
        for(let j=0;j<8;j++){const mid=(near+far)/2;if(at(mid)>0)near=mid;else far=mid}
        result.push([cam.position.x+far*ray.x,cam.position.z+far*ray.z]);
    }
    const b=extent(result);
    return intersection(inflate(b,Math.max(.03,Math.min(b.w,b.h)*.06)),domain)||domain;
}
function metresPerPixel(){
    return cam.position.distanceTo(controls.target)*1000*2*Math.tan(cam.fov*toRad/2)/Math.max(1,$('view').clientHeight);
}
function levelAndTiles(b){
    const scaled=metresPerPixel()/(1.45*Math.min(1.65,renderer.getPixelRatio())),minLevel=6;
    let level=clip(Math.ceil(Math.log2(worldKm*1000/(256*scaled))),minLevel,18);
    for(;;){
        const n=2**level,dx=worldKm/n;
        const left=Math.floor((originX+b.x/worldKm)*n),top=Math.floor((originZ+b.z/worldKm)*n);
        const right=Math.ceil((originX+(b.x+b.w)/worldKm)*n),bottom=Math.ceil((originZ+(b.z+b.h)/worldKm)*n);
        const cols=Math.max(1,right-left),rows=Math.max(1,bottom-top);
        const maxSide=Math.min(12,Math.floor(renderer.capabilities.maxTextureSize/256));
        if(level===minLevel || (cols<=maxSide && rows<=maxSide && cols*rows<=78)){
            const r=box((left/n-originX)*worldKm,(top/n-originZ)*worldKm,
                        ((left+cols)/n-originX)*worldKm,((top+rows)/n-originZ)*worldKm);
            return {level,left,top,cols,rows,r,dx,key:[level,left,top,cols,rows].join('/')};
        }
        level--;
    }
}
function materializeDetail(visible){
    clearDetail();
    if(visible.w>domain.w*.73 && visible.h>domain.h*.73)return;
    const g=meshGeometry(visible,225,165,.025);
    detailMesh=new THREE.Mesh(g,detailMat);land.add(detailMesh);uvBox(cutUV.value,visible);
}
function wantedTiles(a){
    const list=[];
    for(let y=0;y<a.rows;y++)for(let x=0;x<a.cols;x++){
        const wx=a.r.x+(x+.5)*a.dx,wz=a.r.z+(y+.5)*a.dx;
        if(!intersection(box(wx-a.dx/2,wz-a.dx/2,wx+a.dx/2,wz+a.dx/2),domain))continue;
        list.push({key:[a.level,a.top+y,a.left+x].join('/'),x,y,d:(wx-controls.target.x)**2+(wz-controls.target.z)**2});
    }
    return list.sort((u,v)=>u.d-v.d);
}
function availability(){
    if(!atlas)return;
    const base=$('base').value;
    let text='',credit='';
    if(base==='hd'){
        const ok=atlas.tiles.filter(t=>tileCache.has(t.key)).length;
        const missing=atlas.tiles.filter(t=>(bad.get(t.key)||0)>Date.now()).length;
        const m=worldKm*1000/(2**atlas.level*256);
        const res=m>=20?Math.round(m):m.toFixed(m>=2?1:2);
        if(!ok && (!navigator.onLine || missing>=Math.min(5,atlas.tiles.length)))text='高清暂不可用 · 显示 2020 离线影像';
        else if(!ok)text='正在载入高清影像 · 先显示 2020 离线影像';
        else if(ok<atlas.tiles.length)text='现代高清影像 · 已载入 '+ok+'/'+atlas.tiles.length+' 块';
        else text='现代高清影像 · 瓦片约 '+res+' 米/像素';
        credit='影像 © Esri, Vantor, Earthstar Geographics, GIS User Community';
        if(ok<atlas.tiles.length)credit+=' · 离线底图 EOX / Copernicus 2020';
        $('status').dataset.loaded=String(ok);$('status').dataset.level=String(atlas.level);
    }else{
        text=base==='image'?'2020 年 · 离线卫星影像':base==='historic'?'1985 年 5 月 14 日 · Landsat 5 · 30 米':'现代高程 · 地形晕渲';
        credit=base==='image'?'Sentinel-2 cloudless © EOX / Copernicus 2020':base==='historic'?'USGS Landsat Collection 2 · 1985-05-14':'Copernicus DEM';
        $('status').dataset.loaded='0';delete $('status').dataset.level;
    }
    if($('status').textContent!==text)$('status').textContent=text;
    const at=credit+' · 地形 Copernicus DEM · 铁路 © OpenStreetMap';
    if($('credit').textContent!==at)$('credit').textContent=at;
}
function paintAtlas(){
    clearTimeout(redrawTimer);redrawTimer=0;
    if(!atlas)return;
    const a=atlas,ctx=a.canvas.getContext('2d');
    ctx.drawImage(a.back,0,0);
    if($('base').value==='hd')for(const t of a.tiles){
        const image=tileCache.get(t.key);
        if(image)ctx.drawImage(image,t.x*256,t.y*256,256,256);
    }
    const nativeM=a.dx*1000/256;
    tracks(a.canvas,a.r,clip(2.8*metresPerPixel()/nativeM,2.2,9));
    a.texture.needsUpdate=true;availability();requestFrame();
}
function queuePaint(){
    if(!redrawTimer)redrawTimer=setTimeout(paintAtlas,135);
}
function remember(key,img){
    if(tileCache.has(key))tileCache.delete(key);
    tileCache.set(key,img);
    if(tileCache.size>175){
        const visible=new Set(atlas?.tiles.map(t=>t.key));
        for(const [k,bm] of tileCache){if(!visible.has(k)){bm.close?.();tileCache.delete(k);break}}
    }
}
async function tileImage(blob){
    if(typeof createImageBitmap==='function')return createImageBitmap(blob);
    const uri=URL.createObjectURL(blob);
    try{return await photo(uri)}finally{URL.revokeObjectURL(uri)}
}
function nextTiles(){
    if(!atlas || $('base').value!=='hd' || !navigator.onLine)return;
    for(const t of atlas.tiles){
        if(pending.size>=7)break;
        if(pending.has(t.key)||tileCache.has(t.key)||(bad.get(t.key)||0)>Date.now())continue;
        const ctl=new AbortController();pending.set(t.key,ctl);
        const timeout=setTimeout(()=>{ctl.timedOut=true;ctl.abort()},10000);
        fetch(tileRoot+'/tile/'+t.key+'?blankTile=false',{mode:'cors',credentials:'omit',signal:ctl.signal})
            .then(r=>{if(!r.ok)throw new Error('tile '+r.status);return r.blob()})
            .then(tileImage)
            .then(img=>{if(img.width!==256||img.height!==256){img.close?.();throw new Error('tile size')}remember(t.key,img)})
            .catch(()=>{if(!ctl.signal.aborted || ctl.timedOut)bad.set(t.key,Date.now()+45000)})
            .finally(()=>{clearTimeout(timeout);if(pending.get(t.key)===ctl)pending.delete(t.key);queuePaint();nextTiles()});
    }
}
function updatePatch(){
    clearTimeout(timer);timer=0;
    if(!renderer)return;
    const b=screenGroundBounds(),spec=levelAndTiles(b),mode=$('base').value,key=spec.key+':'+mode+':'+(domain===full?'f':'p');
    if(atlas?.cacheKey===key){nextTiles();return}
    const next={...spec,cacheKey:key,canvas:canvas(spec.cols*256,spec.rows*256),back:canvas(spec.cols*256,spec.rows*256)};
    next.texture=texture(next.canvas);next.tiles=wantedTiles(next);
    const old=atlas;atlas=next;
    const active=new Set(mode==='hd'?next.tiles.map(t=>t.key):[]);
    for(const [k,ctl] of pending)if(!active.has(k))ctl.abort();
    materializeDetail(b);background(next.back,next.r);uvBox(patchUV.value,next.r);patchMap.value=next.texture;
    paintAtlas();old?.texture.dispose();nextTiles();
}
function queuePatch(){
    clearTimeout(timer);timer=setTimeout(updatePatch,180);
}
function registerSites(){
    const unique=new Set();
    const important=['亚布力','哈尔滨','绥芬河','牡丹江','治山','尚志','穆棱','海林','开道','筒子沟','石头河子','杜草','高岭子'];
    for(const s of data.sites){
        if(!s.coords)continue;
        const key=s.name+'/'+s.coords.join(',');
        if(unique.has(key))continue;
        unique.add(key);
        const [x,z]=project(s.coords),el=document.createElement('button');
        el.className='tag';el.hidden=true;el.textContent=s.name;el.title=s.name+' · '+s.status;
        el.onclick=()=>{
            tags.forEach(t=>t.el.classList.toggle('on',t.el===el));reveal('车站 '+s.id);
            $('place').textContent=s.name+'　'+s.km+' 公里';
            $('note').textContent=s.status+'。'+(s.alias?'曾用名 '+s.alias+'。':'')+(s.id.startsWith('D')?'开道绕行线，自亚布力':'主线，自哈尔滨')+'起算。';
            $('links').replaceChildren();link('查看站址核查表',root+'full_line_matching/全线站址核查.csv');
        };
        $('labels').append(el);const i=important.indexOf(s.name);
        tags.push({id:s.id,name:s.name,x,z,h:height(x,z),el,priority:i<0?100+i:i});
    }
    tags.sort((a,b)=>a.priority-b.priority);
}
function placeTags(){
    const placed=[],w=$('view').clientWidth,h=$('view').clientHeight;
    const ends=sections.get(selected);
    const ranks=ends?[...tags].sort((a,b)=>Number(ends.name.includes(b.name))-Number(ends.name.includes(a.name))||a.priority-b.priority):tags;
    for(const t of ranks){
        let show=$('markers').checked && placed.length<13 && contains(domain,t.x,t.z);
        let sx=0,sy=0,width=0;
        if(show){
            const alt=t.h*factor()+.009;
            tmpVector.set(t.x,alt,t.z).project(cam);
            sx=(tmpVector.x*.5+.5)*w;sy=(.5-tmpVector.y*.5)*h;
            width=t.name.length*(w<710?11:13)+15;
            show=tmpVector.z>-1 && tmpVector.z<1 && sx>width/2+4 && sx<w-width/2-4 && sy>49 && sy<h-29 &&
                   !placed.some(p=>Math.abs(p.y-sy)<25 && Math.abs(p.x-sx)<(p.w+width)/2+8);
            if(show){
                for(let i=1;i<12;i++){
                    const f=(i/12)**2,x=t.x+(cam.position.x-t.x)*f,z=t.z+(cam.position.z-t.z)*f;
                    if(contains(domain,x,z) && height(x,z)*factor()>alt+(cam.position.y-alt)*f+.012){show=false;break}
                }
            }
        }
        t.el.hidden=!show;if(!show)continue;
        placed.push({x:sx,y:sy,w:width});t.el.style.left=sx+'px';t.el.style.top=sy+'px';
    }
}
function scaleBar(){
    const pixel=metresPerPixel(), target=pixel*92;
    const exp=10**Math.floor(Math.log10(target)), step=[5,2,1].find(k=>k*exp<=target)||1;
    const distance=step*exp;
    $('bar').style.width=Math.max(12,distance/pixel)+'px';
    $('measure').textContent='约 '+(distance>=1000?(+(distance/1000).toFixed(1))+' 公里':Math.round(distance)+' 米');
}
function requestFrame(){
    if(framePending || !renderer)return;
    framePending=true;requestAnimationFrame(()=>{
        framePending=false;renderer.render(scene,cam);placeTags();scaleBar();
    });
}
function sampleNote(mode){
    const site=mode==='bend'?'亚布力旧线弯道':mode==='D04'?'筒子沟站':null;
    const record=data.samples.find(s=>s.site===site);
    if(!record?.metadata?.length||$('base').value!=='hd')return;
    const m=record.metadata[0],date=new Date(m.SRC_DATE2).toISOString().slice(0,10);
    $('links').append(document.createTextNode(site+'影像采于 '+date+'，来源标注 '+m.SRC_RES+' 米。'));
    link('该点影像元数据',record.url);
}
function routeInfo(){
    if(picked){sectionInfo(sections.get(picked));return}
    if(sections.has(currentMode))sectionInfo(sections.get(currentMode));else overviewInfo(currentMode);
    sampleNote(currentMode);
}
function availableExtent(s){
    if(s.coords.length)return extent(s.coords.map(project));
    const pts=[sites.get(s.id),sites.get(s.end)].filter(x=>x?.coords).map(x=>project(x.coords));
    if(pts.length<2){
        const withSites=data.sites.filter(v=>v.id[0]===s.id[0] && v.coords);
        const n=Number(s.id.slice(1));
        const left=withSites.filter(v=>Number(v.id.slice(1))<=n).at(-1);
        const right=withSites.find(v=>Number(v.id.slice(1))>=n+1);
        for(const v of [left,right])if(v)pts.push(project(v.coords));
    }
    return pts.length?extent(pts):domain;
}
function around(point,radius){
    return box(point[0]-radius,point[1]-radius*.66,point[0]+radius,point[1]+radius*.66);
}
function focus(mode,writeHash=true){
    if(!['full','pilot','bend','tunnel'].includes(mode)&&!sections.has(mode))mode=main.dataset.start;
    let region=full,viewBox=full;
    selected=sections.has(mode)?mode:mode==='bend'?'M26':mode==='tunnel'?'D07':'';picked='';tags.forEach(t=>t.el.classList.remove('on'));
    if(mode==='pilot'){
        region=pilot;viewBox=pilot;
    }else if(mode==='bend'){
        region=pilot;viewBox=around(project(data.bend),.22);
    }else if(mode==='tunnel'){
        region=pilot;viewBox=inflate(extent(data.tunnels.flat().map(project)),.7);
    }else if(sections.has(mode)){
        const b=availableExtent(sections.get(mode));
        viewBox=inflate(b,Math.max(.16,Math.max(b.w,b.h)*.092)); 
        if(contains(pilot,b.x,b.z)&&contains(pilot,b.x+b.w,b.z+b.h))region=pilot;
    }
    if($('base').value==='historic' && region===full)$('base').value='hd';
    if(mode==='tunnel'){$('tunnels').checked=true;syncLegend()}
    currentMode=mode;changeDomain(region);paintOverview();
    $('segment').value=selected;
    document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===mode)));
    const x=viewBox.x+viewBox.w/2,z=viewBox.z+viewBox.h/2;
    controls.target.set(x,height(x,z)*factor(),z);
    const dist=Math.max(.43,viewBox.w/(.58*cam.aspect),viewBox.h/.50)*1.08;
    cam.position.copy(controls.target).add(new THREE.Vector3(.095,.82,1).normalize().multiplyScalar(dist));
    cam.near=Math.max(.0008,Math.min(.065,dist/6000));cam.far=Math.max(1400,dist*5);cam.updateProjectionMatrix();
    controls.update();routeInfo();
    if(writeHash){
        try{history.replaceState(null,'','#'+mode)}catch{if(location.hash!=='#'+mode)location.hash=mode}
    }
    // Discard a previous region's texture immediately, including when changing dates.
    if(atlas)atlas.cacheKey='';
    updatePatch();requestFrame();
}
function zoomBy(f){
    const offset=cam.position.clone().sub(controls.target);
    const length=clip(offset.length()*f,controls.minDistance,controls.maxDistance);
    cam.position.copy(controls.target).add(offset.setLength(length));
    controls.update();queuePatch();requestFrame();
}
function onCameraChange(){
    if(!baseMesh)return;
    const nx=clip(controls.target.x,domain.x,domain.x+domain.w),nz=clip(controls.target.z,domain.z,domain.z+domain.h);
    const dx=nx-controls.target.x,dz=nz-controls.target.z;
    // A pan across the mountains keeps the orbit pivot on the displayed terrain.
    const y=height(nx,nz)*factor(), dy=y-controls.target.y;
    controls.target.set(nx,y,nz);cam.position.add(new THREE.Vector3(dx,dy,dz));
    if(contains(domain,cam.position.x,cam.position.z)){
        cam.position.y=Math.max(cam.position.y,height(cam.position.x,cam.position.z)*factor()+.035);
    }
    cam.lookAt(controls.target);cam.near=clip(cam.position.distanceTo(controls.target)/6000,.0008,.065);
    cam.updateProjectionMatrix();queuePatch();requestFrame();
}
function syncLegend(){
    for(const el of document.querySelectorAll('[data-layer]'))el.hidden=!$(el.dataset.layer).checked;
}
function nearestSection(px,pz){
    const limit=metresPerPixel()*14/1000;
    let best=null,bestD=limit;
    for(const part of lines){
        if(!part.id || !$(toggles[part.kind]).checked || !contains(inflate(part.bounds,limit),px,pz))continue;
        for(let i=1;i<part.points.length;i++){
            const [ax,az]=part.points[i-1],[bx,bz]=part.points[i],dx=bx-ax,dz=bz-az,len=dx*dx+dz*dz;
            const t=len?clip(((px-ax)*dx+(pz-az)*dz)/len,0,1):0;
            const d=Math.hypot(ax+t*dx-px,az+t*dz-pz);
            if(d<bestD){bestD=d;best=part.id}
        }
    }
    return best;
}
const raycaster=new THREE.Raycaster(), pointer=new THREE.Vector2();
function pick(event){
    const rect=$('canvas').getBoundingClientRect();
    pointer.set((event.clientX-rect.left)/rect.width*2-1,-(event.clientY-rect.top)/rect.height*2+1);
    raycaster.setFromCamera(pointer,cam);
    const hit=raycaster.intersectObjects([detailMesh,baseMesh].filter(Boolean),false)[0];
    if(!hit)return;
    const id=nearestSection(hit.point.x,hit.point.z);
    if(!id)return;
    selected=picked=id;$('segment').value=id;
    tags.forEach(t=>t.el.classList.remove('on'));
    sectionInfo(sections.get(id));reveal($('info-kind').textContent);
    paintOverview();paintAtlas();requestFrame();
}
function setupPanels(){
    const stage=$('stage'),drawer=$('settings'),opener=$('open-settings'),narrow=matchMedia('(max-width:760px)');
    const setDrawer=open=>{
        drawer.hidden=!open;stage.classList.toggle('drawer-open',open);opener.setAttribute('aria-expanded',String(open));
        if(open && narrow.matches)conceal();
    };
    opener.onclick=()=>setDrawer(drawer.hidden);$('settings-close').onclick=()=>setDrawer(false);
    $('info-close').onclick=conceal;
    document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;if(!$('info').hidden)conceal();else if(!drawer.hidden)setDrawer(false)});
    if(narrow.matches)$('legend').open=false;
    let down=null;
    const hideHint=()=>$('hint').classList.add('gone');
    setTimeout(hideHint,9000);
    $('canvas').addEventListener('pointerdown',e=>{hideHint();down={x:e.clientX,y:e.clientY,t:performance.now()}});
    $('canvas').addEventListener('pointerup',e=>{
        if(down && Math.hypot(e.clientX-down.x,e.clientY-down.y)<6 && performance.now()-down.t<600)pick(e);
        down=null;
    });
    return setDrawer;
}
async function start(){
    const elevation=Promise.all(data.grids.map(readGrid));
    const images=Promise.all(data.photos.map(async r=>({img:await photo(r.uri),b:geographic(r.bounds)})));
    [gridSources,photos]=await Promise.all([elevation,images]);
    renderer=new THREE.WebGLRenderer({canvas:$('canvas'),alpha:true,antialias:true,powerPreference:'high-performance'});
    renderer.setPixelRatio(Math.min(devicePixelRatio||1,2));renderer.outputEncoding=THREE.sRGBEncoding;
    scene=new THREE.Scene();cam=new THREE.PerspectiveCamera(35,1,.004,3200);land=new THREE.Group();scene.add(land);
    const sun=new THREE.DirectionalLight(0xfff6e7,.47);sun.position.set(-28,38,-20);scene.add(sun,new THREE.AmbientLight(0xffffff,.94));
    baseTexture=texture(overview);patchMap.value=baseTexture;baseMat=terrainMaterial(true);detailMat=terrainMaterial(false);
    controls=new THREE.OrbitControls(cam,renderer.domElement);controls.enableDamping=false;
    controls.maxPolarAngle=68*toRad;controls.minPolarAngle=8*toRad;controls.minDistance=.14;controls.zoomSpeed=1.0;
    controls.screenSpacePanning=false;controls.rotateSpeed=.72;controls.addEventListener('change',onCameraChange);
    const resize=()=>{renderer.setSize($('view').clientWidth,$('view').clientHeight,false);cam.aspect=$('view').clientWidth/$('view').clientHeight;cam.updateProjectionMatrix()};
    resize();land.scale.y=factor();registerSites();
    const setDrawer=setupPanels(),narrow=matchMedia('(max-width:760px)');
    document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{
        focus(b.dataset.view);
        if(b.dataset.view==='full')conceal();else{reveal($('info-kind').textContent||'视角');if(narrow.matches)setDrawer(false)}
    });
    $('segment').onchange=()=>{
        focus($('segment').value||'full');
        if($('segment').value){reveal($('info-kind').textContent);if(narrow.matches)setDrawer(false)}else conceal();
    };
    $('base').onchange=()=>{
        if($('base').value==='historic' && domain!==pilot){focus('pilot');return}
        paintOverview();if(atlas)atlas.cacheKey='';updatePatch();routeInfo();
    };
    for(const id of ['historical','imagery','modern','tunnels'])$(id).onchange=()=>{syncLegend();paintOverview();paintAtlas()};
    $('markers').onchange=()=>{syncLegend();requestFrame()};syncLegend();
    $('factor').onchange=()=>{
        const y=height(controls.target.x,controls.target.z)*factor();
        cam.position.y+=y-controls.target.y;controls.target.y=y;land.scale.y=factor();
        controls.update();if(atlas)atlas.cacheKey='';updatePatch();requestFrame();
    };
    $('in').onclick=()=>zoomBy(.64);$('out').onclick=()=>zoomBy(1/.64);
    $('canvas').addEventListener('keydown',e=>{
        if(e.key==='+'||e.key==='='){e.preventDefault();zoomBy(.75);return}
        if(e.key==='-'){e.preventDefault();zoomBy(1/.75);return}
        const n=cam.position.distanceTo(controls.target)*.07,dirs={ArrowLeft:[-n,0],ArrowRight:[n,0],ArrowUp:[0,-n],ArrowDown:[0,n]};
        if(!dirs[e.key])return;e.preventDefault();
        const [x,z]=dirs[e.key];cam.position.x+=x;cam.position.z+=z;controls.target.x+=x;controls.target.z+=z;
        controls.update();
    });
    window.addEventListener('hashchange',()=>{const mode=location.hash.slice(1)||main.dataset.start;if(mode!==currentMode){focus(mode,false);if(currentMode==='full')conceal();else reveal($('info-kind').textContent)}});
    window.addEventListener('online',()=>{bad.clear();nextTiles()});
    window.addEventListener('offline',availability);
    let size=[$('view').clientWidth,$('view').clientHeight].join('x');
    new ResizeObserver(()=>{
        const next=[$('view').clientWidth,$('view').clientHeight].join('x');
        if(size===next)return;
        size=next;resize();if(atlas)atlas.cacheKey='';updatePatch();requestFrame();
    }).observe($('view'));
    $('canvas').addEventListener('webglcontextlost',e=>{e.preventDefault();main.classList.add('failed')});
    $('canvas').addEventListener('webglcontextrestored',()=>{main.classList.remove('failed');paintOverview();if(atlas)atlas.cacheKey='';updatePatch()});
    focus(location.hash.slice(1)||main.dataset.start,false);main.dataset.ready='true';
    if(currentMode!=='full')reveal($('info-kind').textContent);
}
start().catch(err=>{main.classList.add('failed');$('status').textContent='静态预览';console.error(err)});
