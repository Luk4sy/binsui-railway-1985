import sys
import unittest
import csv
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from build_working_map import station_keys, match_candidates, audit_chainages, source_label, candidate_record, write_csv

class CoverageTests(unittest.TestCase):
    def test_alias_candidate_export_preserves_historical_names(self):
        source = dict(record_id='M35', name='奇峰', aliases='石河', chainage_km=311.1)
        match = match_candidates('奇峰', '石河', [dict(candidate_id='node:1',name='石河',aliases='')])[0]
        record = candidate_record(source, match, 'single_name_candidate')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.csv'
            write_csv(path, [record], list(record))
            with path.open(encoding='utf-8-sig') as f:
                restored = next(csv.DictReader(f))
        self.assertEqual(restored['name'], '奇峰')
        self.assertEqual(restored['aliases'], '石河')
        self.assertEqual(restored['osm_name'], '石河')
        self.assertEqual(restored['record_id'], 'M35')
        self.assertEqual(restored['historical_status'], 'unverified')
    def test_relative_source_path_is_resolved_before_provenance(self):
        root = Path.cwd()
        self.assertEqual(source_label(Path('data/raw/file.json'), root), 'data/raw/file.json')
        self.assertEqual(source_label(Path('/tmp/external.json'), root), str(Path('/tmp/external.json').resolve()))
    def test_station_suffix_does_not_change_exact_identity(self):
        self.assertEqual(station_keys(' 亚 布 力 站 '), {'亚布力'})
        self.assertEqual(station_keys('哈尔滨东'), {'哈尔滨东'})

    def test_ambiguous_sites_are_not_silently_accepted(self):
        candidates = [dict(candidate_id='a', name='穆棱', aliases=''),
                      dict(candidate_id='b', name='穆棱站', aliases='')]
        matches = match_candidates('穆棱', '', candidates)
        self.assertEqual(len(matches), 2)
        self.assertEqual({m['candidate_id'] for m in matches}, {'a', 'b'})
        self.assertEqual(match_candidates('不存在', '', candidates), [])

    def test_alias_matches_remain_candidates(self):
        got = match_candidates('甲站', '旧甲', [dict(candidate_id='1', name='旧甲站', aliases='')])
        self.assertEqual(got[0]['match_basis'], 'source_alias')

    def test_branch_start_is_not_linked_to_main_terminus(self):
        rows = [dict(route='main',order=1,name='A',chainage_km=0,interval_km=None),
                dict(route='main',order=2,name='B',chainage_km=10,interval_km=10),
                dict(route='kaidao',order=1,name='B',chainage_km=0,interval_km=None),
                dict(route='kaidao',order=2,name='C',chainage_km=5,interval_km=4.9)]
        warnings = audit_chainages(rows)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]['route'], 'kaidao')
        self.assertAlmostEqual(warnings[0]['delta_km'], 0.1)

if __name__ == '__main__': unittest.main()
