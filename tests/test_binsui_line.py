import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from binsui_track_matching import (Choice, RailNetwork, Section, active_binsui, build_sections,
                                   choose_runs, network_for, reconcile_sites)
from check_binsui_line import verified_segments
from evaluate_station_choices import station_choices
from infer_1985 import distance


class WholeLineMatching(unittest.TestCase):
    def test_model_choice_can_resolve_two_spatially_possible_sites(self):
        lat = 44.91
        sites = [dict(id=k, name=k, lon=x, lat=lat, kind="station") for k, x in
                 (("a1", 128.603), ("a2", 128.604), ("b", 128.63))]
        start = dict(id="M01", order=1, name="起站", route="main", interval_km=None, candidates=sites[:2])
        length = distance((sites[0]["lon"], lat), (sites[2]["lon"], lat)) / 1000
        end = dict(id="M02", order=2, name="终站", route="main", interval_km=length, candidates=sites[2:])
        line = dict(type="way", id=1, tags=dict(name="滨绥线", railway="rail"), nodes=[1, 2],
                    geometry=[dict(lon=x, lat=lat) for x in (128.60, 128.64)])
        net = {"modern": RailNetwork("modern", [line], {c["id"]: c for c in sites}, active_binsui)}
        selections = station_choices(start, {"a1": (1, .9), "a2": (2, .4)}, {"a1": (2, .2), "a2": (1, .8)})
        results = {}
        for policy, allowed in selections.items():
            (segment,), _ = verified_segments([dict(start, candidates=allowed), end], net)
            results[policy] = segment.selected.a if segment.selected else None
        self.assertEqual(results, {"all": None, "mgeo": "a1", "qwen": "a2", "agree": None, "two": None})

    def test_tied_leaders_abstain_and_late_stations_are_ineligible(self):
        row = dict(candidates=[dict(id="modern", kind="station", tags={"start_date": "2018-12-26"}),
                               dict(id="town", kind="settlement"), dict(id="old-a", kind="former_station"),
                               dict(id="old-b", kind="station")])
        ranks = {"modern": (1, .99), "town": (2, .98), "old-a": (3, .8), "old-b": (4, .8)}
        chosen = station_choices(row, ranks, ranks)
        self.assertEqual(chosen["agree"], [])
        self.assertEqual(chosen["mgeo"], [])
        self.assertEqual({c["id"] for c in chosen["two"]}, {"old-a", "old-b"})

    def test_parallel_tracks_must_stay_connected_at_the_middle_station(self):
        # These two tracks run five metres apart and never join. The three markers
        # alternate sides of the formation; a change of track cannot form a route.
        ways = []
        for i, lat in enumerate((44.91000, 44.91005)):
            ways.append(dict(type="way", id=i+10, tags=dict(railway="rail", name="滨绥线"),
                             nodes=[i*2+1, i*2+2], geometry=[dict(lon=x,lat=lat) for x in (128.60,128.65)]))
        stations, candidates = [], {}
        prev = None
        for i, (lon, lat) in enumerate(((128.604,44.91000),(128.622,44.91005),(128.640,44.91000))):
            key = f"s{i}"
            c = dict(id=key, kind="station", lon=lon, lat=lat)
            gap = distance((lon,lat),prev)/1000 if prev else None
            stations.append(dict(id=f"M{i+1:02}", route="main", order=i+1, name=key, interval_km=gap, candidates=[c]))
            candidates[key] = c
            prev = lon, lat
        net = RailNetwork("modern",ways,candidates,active_binsui)
        sections = build_sections(stations,{"modern":net})
        reconcile_sites(sections)
        choose_runs(sections)
        self.assertEqual([s.tier for s in sections], ["ordered","ordered"])
        left, right = (s.selected for s in sections)
        self.assertEqual(left.path[-1], right.path[0])
        self.assertLess(max(v[1] for v in (net.coords[n] for n in left.path+right.path))-
                        min(v[1] for v in (net.coords[n] for n in left.path+right.path)), .00001)

    def test_conflicting_sites_at_shared_junction_do_not_get_drawn(self):
        a = dict(name="站一", id="M25")
        b = dict(name="亚布力", id="M26")
        c = dict(name="亚布力", id="D01")
        d = dict(name="明新屯", id="D02")
        segs=[Section(a,b,None,choices=[Choice("one","west",(1,2),100,0)]),
              Section(c,d,None,choices=[Choice("east","two",(3,4),100,0)])]
        self.assertEqual(reconcile_sites(segs)["亚布力"],set())
        self.assertTrue(all(not s.choices for s in segs))

    def test_route_table_boundary_and_known_realignments(self):
        a = dict(route="main", order=56)
        b = dict(route="kaidao", order=1)
        self.assertEqual(build_sections([a,b],{}),[])
        self.assertEqual(network_for(dict(route="main",order=26)),"gaoling")
        self.assertEqual(network_for(dict(route="main",order=40)),"east")
        self.assertEqual(network_for(b),"modern")
