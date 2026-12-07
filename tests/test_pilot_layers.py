import unittest
from pathlib import Path
import geopandas as gpd

FILE = Path(__file__).resolve().parents[1] / 'outputs/yabuli_zhishan/pilot.gpkg'


class PilotLayerTest(unittest.TestCase):
    def test_only_tunnels_support_historical_geometry(self):
        lines = gpd.read_file(FILE, layer='historical_proxies')
        self.assertEqual(set(lines.osm_id), {'181492133', '554597913'})
        self.assertTrue(lines.length_m.between(3750, 3950).all())
        self.assertEqual(set(lines.status), {'地物候选，现代几何近似'})

    def test_portals_are_not_stations(self):
        points = gpd.read_file(FILE, layer='station_candidates')
        self.assertEqual(set(points.name), {'亚布力', '鱼池', '开道', '虎峰'})
        self.assertIn('60', points.loc[points.name == '虎峰', 'evidence'].item())
