# 1985 年前后滨绥铁路重建

*GeoAI-assisted Reconstruction and Visualization of the Binsui Railway circa 1985*

Jingxu PENG · HKUST(GZ) · UGOD5300 Introduction to GeoAI

从哈尔滨到绥芬河，1985 年的列车经过哪些站，今天还能辨认出哪些旧线？本项目以《黑龙江省志·铁路志》的车站表为起点，用站序、里程、轨道数据和同时期卫星影像逐段重建路线。地图上的每一段推测线都能追溯到相应的判断依据。

**[打开 2D 历史与现代对照图](https://101.201.221.94/binsui/) · [打开 3D 卫星地形图](https://101.201.221.94/binsui/3d.html)**

2D 地图左侧展示 1985 年重建结果，右侧展示现代铁路。3D 地图将重建线路叠加在现代地形上。点击站点或区段可查看史料里程和判断依据。

## 结果

| 研究范围 | 史料记载里程 | 已绘区段 / 全部区段 | 待核 |
| --- | ---: | ---: | ---: |
| 哈尔滨—绥芬河主线 | 544.5 公里 | 34 / 55 | 21 |
| 亚布力—治山开道绕行线 | 47.2 公里 | 4 / 7 | 3 |

两张表共 64 条车站记录。MGeo 和 Qwen3-Reranker-0.6B 分别为 232 组“历史车站—候选地点”配对排序。GIS 再按历史站序检查相邻站能否沿同一条铁路连通，并把沿轨距离与志书里程比较。这一步支持绘制 36 段。1985 年多期 Landsat 影像又为亚布力—石头河子和筒子沟—开道两段提供了依据，最终绘出 38 段，另有 24 段保留空缺。

## 研究数据

- [1985 年车站表转录](data/raw/gazetteer/stations_1985.csv)收录站名、曾用名、站序、里程和志书出处。
- [候选地点与模型得分](outputs/full_line_matching/全线候选评分.csv)和[选址对照实验](outputs/full_line_matching/待核区段模型选址实验.md)记录两种模型对同一批地点的判断。
- [综合重建线路（GeoJSON）](outputs/1985滨绥线综合重建.geojson)可直接在 QGIS 中打开。[逐段核查表（CSV）](outputs/全线区段重建核查.csv)包含全部 62 段。
- [1985 年影像核查结果](outputs/全线1985影像核查/25段影像核查.csv)记录补画区段及其余缺口。[项目总结](项目总结.md)解释案例、方法和局限。

## 本地复现

以下命令在仓库根目录运行，使用 Python 3.12。仓库保存了本次实验的候选地点、两种模型的原始评分以及影像核查结果，可以从这些数据重新生成线路和两张地图。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock.txt
python scripts/check_binsui_line.py
python scripts/evaluate_station_choices.py
```

从 Esri 获取 2D 地图使用的全线地形底图，再生成页面并启动预览。

```sh
curl -fL --retry 2 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Shaded_Relief/MapServer/export?bbox=14058602.578,5488684.448,14622864.224,5772340.302&bboxSR=3857&imageSR=3857&size=1850,930&format=jpg&f=image' -o data/raw/binsui_basemaps/relief.jpg
python scripts/build_line_overview.py
python scripts/build_terrain_preview.py
python -m unittest discover -s tests
python -m http.server 8000 --bind 127.0.0.1 --directory outputs
```

在本机浏览器打开 [2D 全线总览](http://127.0.0.1:8000/全线车站总览.html)或 [3D 全线地形](http://127.0.0.1:8000/滨绥铁路三维重建.html)。

## 资料与署名

- 车站史料来自《黑龙江省志·铁路志》第 77–79 页的车站表，辅以《牡丹江铁路分局志（1896–1993）》核对。公开数据保留志书页码及表内行号。
- 轨道和车站使用 © OpenStreetMap contributors 的数据，适用 ODbL。历史地名候选另取自 MCGD 与哈佛 TGAZ。[OpenStreetMap 署名与许可](https://www.openstreetmap.org/copyright) · [MCGD 数据集](https://zenodo.org/records/22094815) · [Harvard TGAZ](https://gis.harvard.edu/projects/temporal-gazetteer-tgaz)
- 两个模型分别对相同的历史车站和候选地点打分，模型权重可从发布方取得。[MGeo](https://modelscope.cn/models/iic/mgeo_geographic_textual_similarity_rerank_chinese_base) · [Qwen3-Reranker-0.6B](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B)
- 1985 年影像来自 USGS Landsat 5 TM。现代在线影像及地形底图由 Esri 提供。离线卫星底图采用 EOX Sentinel-2 cloudless（含经修改的 2020 年 Copernicus Sentinel 数据），影像及其改编采用 CC BY-NC-SA 4.0。[USGS Landsat](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-reflectance) · [EOX 影像](https://s2maps.eu/) · [影像许可](https://creativecommons.org/licenses/by-nc-sa/4.0/)
- 高程来自 Copernicus DEM GLO-90 与 GLO-30。Produced using Copernicus WorldDEM-90 and WorldDEM-30 © DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018, provided under COPERNICUS by the European Union and ESA, all rights reserved. [地形与影像来源记录](data/processed/terrain_3d/sources.json)
