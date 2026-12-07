"""Publish a figure, an offline map and the dated evidence for the historical rail pilot."""
import base64
import csv
import io
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, patheffects
from matplotlib.lines import Line2D
import numpy as np
from PIL import Image
import rasterio
from rasterio.warp import transform as reproject_points

from fetch_landsat_rail_pilot import CATALOG, ITEM, ROOT

OUT = ROOT / "outputs/yabuli_zhishan/1985影像寻线"
OTHER = {"05-21": "LT05_L2SP_117029_19850521_02_T1", "11-06": "LT05_L2SP_116029_19851106_02_T1"}
FIGURE = "亚布力旧线影像复查.png"


def b64(data):
    return base64.b64encode(data).decode("ascii")


def read_csv(name):
    with (OUT/name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def draw(fs):
    for path in ("/System/Library/Fonts/STHeiti Medium.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        if Path(path).exists():
            font_manager.fontManager.addfont(path)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=path).get_name()
            break
    selected = {f["properties"]["date"]: f for f in fs if f["properties"].get("role") == "image_path"
                and f["properties"]["id"] == "M26"}
    def xy(f):
        points = np.asarray(f["geometry"]["coordinates"])
        return np.asarray(reproject_points("EPSG:4326", "EPSG:3857", points[:, 0], points[:, 1]))
    may = xy(selected["05-14"])
    day = "05-21" if "05-21" in selected else "11-06"
    other = xy(selected[day])
    fig, axes = plt.subplots(1, 2, figsize=(13.4, 5.7), facecolor="#f8f7f0")
    fig.subplots_adjust(left=.026, right=.974, bottom=.21, top=.77, wspace=.037)
    fig.text(.027, .94, "亚布力站东侧  ·  1985 年旧线弯道", color="#193b32", fontsize=23, va="top")
    fig.text(.028, .855, "同一地点、同一比例尺。两个圆点之间是已有旧线记录缺失的部分。", fontsize=12, color="#42594f")
    x, y = may
    xspan, yspan = np.ptp(x)+1400, np.ptp(y)+1180
    ratio = 1.95
    xspan, yspan = max(xspan, ratio*yspan), max(yspan, xspan/ratio)
    cx, cy = (x.min()+x.max())/2, (y.min()+y.max())/2
    for ax, date, heading in zip(axes, ("05-14", day), ("5 月 14 日影像", "5 月 21 日独立复查" if day=="05-21" else "11 月 6 日复查")):
        with rasterio.open(OUT/(date+"配准真彩.tif")) as ds:
            image = np.moveaxis(ds.read(), 0, -1)
            ax.imshow(image, extent=(ds.bounds.left, ds.bounds.right, ds.bounds.bottom, ds.bounds.top), interpolation="nearest")
        ax.set(xlim=(cx-xspan/2, cx+xspan/2), ylim=(cy-yspan/2, cy+yspan/2))
        ax.set_axis_off()
        ax.set_title(heading, loc="left", fontsize=13, color="#31443c", pad=6)
        if ax is axes[1]:
            ax.plot(x[[0,-1]], y[[0,-1]], ls=":", color="white", linewidth=1.25,
                    path_effects=[patheffects.withStroke(linewidth=2.5, foreground="#45483e")])
            ax.plot(*may, lw=2.5, color="#f6ab38",
                    path_effects=[patheffects.withStroke(linewidth=3.6, foreground="#313932")])
            ax.plot(*other, lw=1.55, ls=(0,(4,3)), color="#91f5f1",
                    path_effects=[patheffects.withStroke(linewidth=2.2, foreground="#315451")])
        for idx, name, offset in ((0,"亚布力候选站址",(7,5)),(-1,"已有旧线的端点",(-7,-8))):
            ax.scatter(x[idx],y[idx],s=27,facecolor="#fcf9ed",edgecolor="#24382c",linewidth=1,zorder=7)
            ax.annotate(name,(x[idx],y[idx]),xytext=offset,textcoords="offset points",va="bottom" if idx==0 else "top",
                        ha="left" if idx==0 else "right", fontsize=9.2,color="white",
                        path_effects=[patheffects.withStroke(linewidth=2.7,foreground="#172b24")])
        left, bottom = cx-xspan*.44, cy-yspan*.40
        span = 1000 / np.cos(np.deg2rad(44.92))
        ax.plot([left,left+span], [bottom,bottom], color="white", lw=2.2,
                path_effects=[patheffects.withStroke(linewidth=4,foreground="#2d3b32")])
        ax.text(left,bottom+60,"1 公里",fontsize=9,color="white",
                path_effects=[patheffects.withStroke(linewidth=2.5,foreground="#263d32")])
    handles = [Line2D([],[],color="#c17d19",lw=3,label="5 月 14 日推测线"),
               Line2D([],[],color="#287f83",lw=2,ls="--",label="独立日期推测线"),
               Line2D([],[],color="#6b6e63",lw=2,ls=":",label="两端直接连线")]
    fig.legend(handles=handles,loc="lower left",bbox_to_anchor=(.024,.082),ncol=3,frameon=False,fontsize=11)
    fig.text(.028,.054,"USGS Landsat 5 TM  |  地面像元 30 米  |  旧线端点 © OpenStreetMap contributors  |  史料里程取自《黑龙江省志·铁路志》",
             fontsize=9,color="#51635c")
    fig.savefig(OUT/FIGURE,dpi=125,facecolor=fig.get_facecolor())
    plt.close(fig)


def web_image(day):
    with rasterio.open(OUT/(day+"配准真彩.tif")) as ds:
        img = Image.fromarray(np.moveaxis(ds.read(),0,-1))
    out = io.BytesIO()
    img.save(out,"JPEG",quality=91)
    return "data:image/jpeg;base64,"+b64(out.getvalue())


def report(rows, controls, stats):
    r = rows[0]
    reg = stats["registration"]
    west_km = float(r["五月推测全段公里"])-float(r["保留旧轨迹公里"])
    third = r["5月21日复查全段公里"]
    lines = ["# 1985 年亚布力—治山旧铁路影像试验", "",
             f"原有核查留下 6 个待核区段。5 个地表区段实际运行寻线，杜草—治山涉及地下双隧道。本次有 {stats['promoted']} 个区段可在试点图层中补为推测走向。", "",
             f"**亚布力—石头河子**。省志表 2-3 记 10.2 公里。沿已有旧线记录的 {r['保留旧轨迹公里']} 公里保留原几何。"
             f"亚布力站到该记录端点之间，5 月 14 日影像给出 {west_km:.2f} 公里弯线，接回后全段 {r['五月推测全段公里']} 公里。"
             f"5 月 21 日和 11 月 6 日分别为 {third}、{r['十一月推测全段公里']} 公里。", "",
             f"弯道最远偏离两端直连 {r['五月路径偏离直线最远米']} 米。5 月 14 日推测线上，离直线超过 60 米的 {r['弯曲检验样本数']} 个采样点中，"
             f"{r['独立影像重现弯曲部分百分比']}% 距离 5 月 21 日单独提取的路线不超过 60 米。"
             f"只把今天连通的滨绥正线接回旧线记录，也得到 {r['仅用现轨接旧线的全段公里']} 公里。影像给这条弯线补上了同年可见的地表依据。"
             "候选站坐标沿用前期核查，具体轨道及站中心仍有定位误差。", "",
             f"[互动对照图](影像寻线对照.html) · [配准影像对照图]({FIGURE}) · [新增推测区段 GeoJSON](影像支持的新增区段.geojson)", "",
             "## 六个待核区段", "",
             "| 区段 | 史料公里 | 5 月 14 日全段公里 | 11 月 6 日全段公里 | 试点结论 |",
             "|---|---:|---:|---:|---|"]
    for row in rows:
        lines.append("| "+" | ".join(str(row[k] or "—") for k in
                     ("区段", "史料公里", "五月推测全段公里", "十一月推测全段公里", "判定"))+" |")
    lines.extend(["", "高岭子—治山留下约 810 米缺口。两个端点直接连线已经能复现 5 月的结果。筒子沟—开道有相似轨迹，整段盲测仍不足。杜草—治山的地表图像不能分辨地下两座隧道。四个仍待核的地表区段都可在互动图中逐段查看。", "",
                  "## 影像、定位与检验", "",
                  f"两期主试验用 USGS Landsat 5 TM 的六个反射波段和云、阴影、积雪、饱和像元掩膜，按原生 UTM 52N 的 30 米网格处理。"
                  f"5 月 14 日产品为 Tier 2。以 11 月 6 日 Tier 1 作空间基准，用 {reg['fit_patches']} 个影像小块对齐，再用另外 {reg['validation_patches']} 个检验。"
                  f"两景相对偏移的中位数从 {reg['before_median_m']} 米降至 {reg['after_median_m']} 米，90% 分位数为 {reg['after_p90_m']} 米。该数值描述两张影像的相对位置。"
                  "5 月 21 日为相邻轨道的 Tier 1 产品，保留原始定位，只覆盖西端目标。"
                  f" [5 月 14 日影像档案]({CATALOG+ITEM}) · [5 月 21 日]({CATALOG+OTHER['05-21']}) · [11 月 6 日]({CATALOG+OTHER['11-06']}) · [USGS 产品说明](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-reflectance)", "",
                  f"在试区及盲测线外至少 1 公里，用 {stats['training_km_outside_pilot']:.1f} 公里已有站序、里程支持的轨迹作近似样本。"
                  "各日期分别训练随机森林，学习反射率、植被与水体指数、邻域亮度差和边缘，用轨迹两侧及试区外的道路、河流作背景样本。"
                  "试区内只给两个端点，在影像像素上寻找连续、代价较低的路径。书中公里数在寻线后检查。现有铁轨没有作为试区的寻路底图。"
                  "本次道路和河流对照取自现代 OSM，可能遗漏 1985 年的山路。", "",
                  "先用五段已有空间依据的铁路作盲测，每段分别遮住整段、中部 810 米和中部约 4.8 公里，看两个日期能否各自找回。"
                  "按 30 米采样，去除两端各 60 米，双向计算距离另一条线不超过 60 米的比例，取较低值。"
                  "这是内部线路对照，参考轨迹本身也有历史定位误差。", "",
                  "| 隐去的范围 | 两日期均找回至少 70% | 直接连两端也能找回至少 70% |", "|---|---:|---:|"])
    for typ in ("短缺口","长缺口","整段"):
        subset=[v for v in controls if v["检验"]==typ]
        lines.append(f"| {typ} | {sum(int(v['两日期均达70%']) for v in subset)} / {len(subset)} | "
                     f"{sum(float(v['直连与参考线重合百分比']) >= 70 for v in subset)} / {len(subset)} |")
    lines.extend(["", "两期初筛采用项目里程容差（同时满足相差不超过 8% 和 800 米）。另要求配准检查 90% 在 60 米内，"
                  "同尺度对照至少 3/5 且同一支线有一例通过，两期路径重合至少 70%，用另一日期的像元检验时至少 65% 的采样点强于两侧背景，"
                  "邻近已知道路或河流的比例各低于一半。这些是试点的筛选条件。", "",
                  "西端的长缺口初筛仅 2/5 个对照通过。因此另取当时未用于选线的 5 月 21 日影像，对该处单独复查。判据为三景两两重合的最低值至少 70%，"
                  "至少十个显著偏离直线的采样点中有 70% 被第三景重现，第三景侧向对照至少 65%，且有连通的现轨候选独立吻合、全段里程通过。"
                  "初筛和个案复查的结果分别记录。一个个案通过不能用来估算全线识别准确率。", "",
                  "[六段逐项结果](待核区段影像对照.csv) · [五段盲测明细](盲测区段.csv) · [配准与训练记录](试验统计.json) · [两期相似度栅格](两期影像铁路相似度.tif) · [探索线索 GeoJSON](寻线线索.geojson)", "",
                  "## 复现", "",
                  "项目中的栅格、道路及站址缓存齐全时，在项目目录用试验环境运行以下命令即可重建结果和地图。", "",
                  "```sh", "tmp/landsat-geo-venv/bin/python scripts/check_landsat_rail.py",
                  "tmp/landsat-geo-venv/bin/python scripts/publish_landsat_rail.py", "```", "",
                  "影像缓存可用同一解释器运行 `scripts/fetch_landsat_rail_pilot.py`，分别传入上方三景档案的产品编号。"
                  "本试验使用 rasterio 1.4.4、scikit-image 0.26.0、scikit-learn 1.9.0、SciPy 1.17.1、pyogrio、Shapely 和 Matplotlib。"
                  "随机种子为 1985。原始波段和 SHA-256 校验保存在 `data/raw/landsat`。", ""])
    (OUT/"试验说明.md").write_text("\n".join(lines), encoding="utf-8")


def build():
    fs=json.loads((OUT/"寻线线索.geojson").read_text())["features"]
    rows, controls=read_csv("待核区段影像对照.csv"), read_csv("盲测区段.csv")
    stats=json.loads((OUT/"试验统计.json").read_text())
    draw(fs)
    report(rows, controls, stats)
    vendor=ROOT/"data/raw/terrain/vendor/leaflet"
    text=Path(__file__).with_name("landsat_rail_view.html").read_text()
    data={"features":fs, "rows":rows, "images":{d:web_image(d) for d in ("05-14","05-21","11-06")}}
    for token, value in [("/* LEAFLET */",(vendor/"leaflet.css").read_text()),("/* LIB */",(vendor/"leaflet.js").read_text()),
                         ("__FIGURE__",b64((OUT/FIGURE).read_bytes())),("/* VIEW DATA */",json.dumps(data,ensure_ascii=False))]:
        text=text.replace(token,value)
    (OUT/"影像寻线对照.html").write_text(text,encoding="utf-8")


if __name__=="__main__":
    build()
