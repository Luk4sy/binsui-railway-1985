"""Conservative alignment proxies on a named, topologically connected OSM track graph."""
from collections import defaultdict
from heapq import heappop, heappush
from math import asin, cos, radians, sin, sqrt

SNAP_M = 200
MAX_ERROR_RATIO = .08
MAX_ERROR_M = 800


def distance(a, b):
    lon, lat = map(radians, a)
    x, y = map(radians, b)
    h = sin((y-lat)/2)**2 + cos(lat)*cos(y)*sin((x-lon)/2)**2
    return 12742017.6 * asin(sqrt(h))


def active_binsui(tags):
    return tags.get('name') == '滨绥线' and tags.get('railway') == 'rail' and not tags.get('service')


def graph(elements, include=active_binsui):
    coords, edges = {}, defaultdict(dict)
    for way in elements:
        tags = way.get('tags', {})
        if way['type'] != 'way' or not include(tags):
            continue
        ids = way['nodes']
        for node, point in zip(ids, way['geometry'], strict=True):
            coords[node] = (point['lon'], point['lat'])
        for a, b in zip(ids, ids[1:]):
            edge = distance(coords[a], coords[b]), way['id']
            edges[a][b] = edges[b][a] = edge
    return coords, edges


def anchors(station, coords):
    if len(station['hits']) != 1:
        return []
    _, lat, lon = station['hits'][0]
    return [(node, dist) for node, pt in coords.items()
            if abs(pt[0]-lon)<.004 and abs(pt[1]-lat)<.003
            and (dist := distance((lon,lat),pt)) <= SNAP_M]


def route(starts, ends, edges):
    # Minimize rail length plus both snap distances independently of historical mileage.
    ends = dict(ends)
    queue, best, parent = [], {}, {}
    for node, offset in starts:
        best[node] = offset
        heappush(queue,(offset,node))
    finish, cost = None, float('inf')
    while queue:
        score,node = heappop(queue)
        if score >= cost:
            break
        if score != best[node]:
            continue
        if node in ends and score+ends[node] < cost:
            cost,finish = score+ends[node],node
        for nxt,(length,_) in edges[node].items():
            value = score+length
            if value < best.get(nxt,float('inf')):
                best[nxt],parent[nxt] = value,node
                heappush(queue,(value,nxt))
    path = []
    while finish is not None:
        path.append(finish)
        finish = parent.get(finish)
    return path[::-1]


def infer(stations,elements):
    coords,edges = graph(elements)
    points = {s['id']:anchors(s,coords) for s in stations}
    features = []
    for a,b in zip(stations,stations[1:]):
        if a['id'][0] != b['id'][0]:
            continue
        key=a['id']
        km=round(float(b['km'])-float(a['km']),3)
        props=dict(start=key,end=b['id'],names=a['name']+'—'+b['name'],historical_km=km,
                   status='unresolved',reason='',source='铁路志 表'+b['table']+' 第'+b['page']+'页')
        geometry=None
        if key[0]=='M' and 26<=int(key[1:])<30:
            props['reason']='高岭子旧线已封闭，现线不可代用'
        elif key[0]=='M' and int(key[1:])>=40:
            props['reason']='牡丹江—绥芬河改线影响待分段核实'
        elif not points[key] or not points[b['id']]:
            props['reason']='端点缺唯一匹配，或附近200米内缺少具名轨道节点'
        else:
            path=route(points[key],points[b['id']],edges)
            if len(path)<2:
                props['reason']='具名轨道未找到连通路径'
            else:
                links=[edges[m][n] for m,n in zip(path,path[1:])]
                length=sum(x[0] for x in links)
                error=abs(length-km*1000)
                props.update(track_km=round(length/1000,3),difference_m=round(error))
                if error<=min(MAX_ERROR_M,km*1000*MAX_ERROR_RATIO):
                    geometry=dict(type='LineString',coordinates=[coords[n] for n in path])
                    props.update(status='inferred',reason='相邻站、轨道连通、里程相符；1985年线位待独立核实',
                                 osm_ways=list(dict.fromkeys(x[1] for x in links)))
                else:
                    props['reason']='现代轨道长度与历史里程差超出筛选阈值'
        features.append(dict(type='Feature',properties=props,geometry=geometry))
    return features
