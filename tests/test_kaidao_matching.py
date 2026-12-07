import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_kaidao_tracks import check_routes
from infer_1985 import distance


class StationProjectionTest(unittest.TestCase):
    def check_chain(self, longitudes, middle_kind="former_station"):
        lat = 44.91
        ends = (128.6, 128.64)
        way = dict(type="way", id=1, tags={"name": "滨绥线", "railway": "rail"}, nodes=[10, 11],
                   geometry=[dict(lon=lon, lat=lat) for lon in ends])
        candidates = {}
        stations = []
        for i, lon in enumerate(longitudes):
            key = f"point-{i}"
            c = dict(id=key, lon=lon, lat=lat, kind=middle_kind if i == 1 else "station")
            candidates[key] = c
            interval = distance((longitudes[i-1], lat), (lon, lat))/1000 if i else None
            stations.append(dict(candidates=[c], interval_km=interval))
        return check_routes(stations, candidates, [way])

    def test_mid_segment_stop_can_match_far_from_shape_vertices(self):
        gaps, chains = self.check_chain((128.602, 128.62, 128.638))
        self.assertLess(gaps["point-1"], 2)
        self.assertGreater(distance((128.62, 44.91), (128.6, 44.91)), 200)
        self.assertEqual(len(chains), 1)
        first, second = chains[0]["parts"]
        self.assertEqual(first["coords"][-1], second["coords"][0])
        self.assertAlmostEqual(first["modern_track_km"], first["historical_km"], places=3)

    def test_matching_each_distance_cannot_reverse_the_station_order(self):
        _, chains = self.check_chain((128.602, 128.632, 128.625))
        self.assertEqual(chains, [])

    def test_settlement_on_the_line_does_not_anchor_a_station(self):
        _, chains = self.check_chain((128.602, 128.62, 128.638), middle_kind="settlement")
        self.assertEqual(chains, [])
