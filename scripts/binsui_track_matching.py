"""Compare historical station intervals with connected tracks without crossing route tables."""
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise, product
import math
import re

from check_kaidao_tracks import RAIL, project_on_graph
from infer_1985 import MAX_ERROR_M, MAX_ERROR_RATIO, active_binsui, graph, route

PARALLEL_M = 12
NETWORK_NAMES = {"modern": "现代具名滨绥线", "gaoling": "高岭子已拆旧线", "east": "牡绥段具名旧轨迹"}


def network_for(station):
    if station["route"] == "main":
        if 26 <= station["order"] < 30:
            return "gaoling"
        if station["order"] >= 40:
            return "east"
    return "modern"


def old_east(tags):
    labels = "|".join(tags.get(k, "") for k in ("name", "old_name", "railway:name"))
    return (any(w in labels for w in ("老滨绥铁路", "滨绥线旧线", "滨绥铁路旧线", "滨绥线（旧线）"))
            and tags.get("railway") in ("rail", "abandoned", "disused", "razed", "dismantled", "demolished")
            and not tags.get("service") and "宽轨" not in labels)


def old_gaoling(tags):
    return ("高岭子" in (tags.get("name", "") + tags.get("old_name", ""))
            and tags.get("railway") in ("abandoned", "disused", "razed", "dismantled", "demolished"))


def usable_station(candidate):
    year = re.match(r"^(\d{4})", candidate.get("tags", {}).get("start_date", ""))
    return candidate["kind"] in RAIL and (not year or int(year[1]) <= 1985)


@dataclass
class Choice:
    a: str
    b: str
    path: tuple
    length: float
    offset: float


class RailNetwork:
    def __init__(self, name, elements, candidates, include):
        self.name = name
        self.coords, self.edges, self.gaps, self.nodes = project_on_graph(
            *graph(elements, include), candidates, parallel_slack_m=PARALLEL_M)

    @lru_cache(maxsize=8192)
    def shortest(self, a, b):
        path = tuple(route([(a, 0)], [(b, 0)], self.edges))
        length = sum(self.edges[u][v][0] for u, v in pairwise(path)) if path else math.inf
        return path, length

    def options(self, first, last, target):
        choices, measured = [], []
        for a, b in product(first, last):
            if a == b:
                continue
            for (i, left), (j, right) in product(self.nodes.get(a, {}).items(), self.nodes.get(b, {}).items()):
                if i == j:
                    continue
                path, length = self.shortest(i, j)
                if not path:
                    continue
                measured.append((a, b, length))
                if abs(length-target) <= min(MAX_ERROR_M, MAX_ERROR_RATIO*target):
                    choices.append(Choice(a, b, path, length, left+right))
        return choices, measured

    def joins(self, left, right):
        if left.b != right.a or left.path[-1] != right.path[0]:
            return False
        # The middle station lies on a shortest path between the outer two,
        # preserving the same test as the three-station pilot. One metre covers rounding.
        _, direct = self.shortest(left.path[0], right.path[-1])
        return abs(left.length + right.length - direct) <= 1.0


@dataclass
class Section:
    a: dict
    b: dict
    net: RailNetwork
    choices: list = field(default_factory=list)
    measured: list = field(default_factory=list)
    reason: str = ""
    selected: Choice | None = None
    tier: str = "unresolved"

    @property
    def km(self):
        return self.b["interval_km"]


def build_sections(stations, networks):
    sections = []
    for a, b in pairwise(stations):
        if a["route"] != b["route"]:
            continue
        net = networks[network_for(a)]
        seg = Section(a, b, net)
        sections.append(seg)
        first, last = ([c["id"] for c in s["candidates"] if usable_station(c)] for s in (a, b))
        if not first or not last:
            missing = [s["name"] for s, ids in ((a, first), (b, last)) if not ids]
            seg.reason = "、".join(missing) + "缺少可用于1985年的车站候选"
            continue
        choices, measured = net.options(first, last, seg.km*1000)
        seg.choices, seg.measured = choices, measured
        if not choices:
            if measured:
                seg.reason = "可达轨道的长度与史料站间里程不符"
            elif not any(k in net.nodes for k in first) or not any(k in net.nodes for k in last):
                seg.reason = NETWORK_NAMES[net.name] + "在一个或两个端点200米内缺少可接轨道"
            else:
                seg.reason = NETWORK_NAMES[net.name] + "在两个端点之间缺少连通路径"
    return sections


def reconcile_sites(sections):
    """Require a single physical station ID at overlapping intervals and named junctions."""
    supports = {}
    for seg in sections:
        if seg.choices:
            for s, values in ((seg.a, {c.a for c in seg.choices}), (seg.b, {c.b for c in seg.choices})):
                supports.setdefault(s["name"], []).append(values)
    common = {s: set.intersection(*values) for s, values in supports.items()}
    for seg in sections:
        if not seg.choices:
            continue
        left, right = (common[s["name"]] for s in (seg.a, seg.b))
        if len(left) != 1 or len(right) != 1:
            seg.reason = "相邻区段对站址有冲突或存在多个可行地点"
            seg.choices = []
        else:
            seg.choices = [c for c in seg.choices if c.a in left and c.b in right]
            if not seg.choices:
                seg.reason = "两端分别匹配的站址无法组成同一条可行路径"
    return common


def choose_runs(sections):
    """Choose track projections consistently across successive intervals on the same network."""
    run, states = [], []

    def finish():
        if not run:
            return
        _, _, path = min(states, key=lambda s: (s[0], s[1]))
        tier = "ordered" if len(run) >= 2 else "pair"
        for seg, opt in zip(run, path, strict=True):
            seg.selected, seg.tier = opt, tier
            seg.reason = "连续至少三站，顺序和各段里程相符" if tier == "ordered" else "两端车站与里程相符，相邻第三站待核"

    for seg in sections:
        adjacent = run and run[-1].b["id"] == seg.a["id"] and run[-1].net is seg.net
        if not seg.choices or not adjacent:
            finish()
            run, states = [], []
        if not seg.choices:
            continue
        if not run:
            run = [seg]
            states = [(opt.offset, opt.length, [opt]) for opt in seg.choices]
            continue
        advanced = []
        for opt in seg.choices:
            parents = [s for s in states if seg.net.joins(s[2][-1], opt)]
            if parents:
                offset, length, path = min(parents, key=lambda s: (s[0], s[1]))
                advanced.append((offset+opt.offset, length+opt.length, path+[opt]))
        if advanced:
            run.append(seg)
            states = advanced
        else:
            # Do not bridge incompatible track strands or a reversal through the middle station.
            finish()
            run, states = [], []
            seg.reason = "单段里程相符，但与前段的接轨位置或站序冲突"
    finish()
