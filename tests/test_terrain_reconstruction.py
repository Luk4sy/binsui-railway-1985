"""The historical 3D layer must follow the audited intervals, including their gaps."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_terrain_preview import map_data


class TerrainReconstructionTest(unittest.TestCase):
    def test_3d_uses_the_audited_geometry_and_evidence_for_every_interval(self):
        source = json.loads((ROOT / "outputs/1985滨绥线综合重建.geojson").read_text())
        atlas = map_data()
        intervals = {item["id"]: item for item in atlas["sections"]}
        self.assertEqual(len(intervals), len(source["features"]))
        for feature in source["features"]:
            p = feature["properties"]
            actual = intervals[p["start"]]
            with self.subTest(interval=p["start"]):
                self.assertEqual(actual["end"], p["end"])
                self.assertEqual(actual["tier"], p["tier"])
                self.assertEqual(actual["coords"], feature["geometry"]["coordinates"] if feature["geometry"] else [])
                self.assertEqual(actual["proof"], p.get("evidence_file"))
        self.assertTrue(atlas["modern"])
        self.assertEqual(len(atlas["tunnels"]), 2)


if __name__ == "__main__":
    unittest.main()
