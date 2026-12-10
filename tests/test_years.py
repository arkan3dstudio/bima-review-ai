import json, shutil, tempfile, unittest
from pathlib import Path
from unittest import mock
from fastapi import HTTPException
from fastapi.testclient import TestClient
import app.main as M

SRC = M.YEARS[2026]['dir']

class MultiYearTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True)
        shutil.copytree(SRC, self.tmp / '2026')
        shutil.copytree(SRC, self.tmp / '2027')
        meta = json.loads((self.tmp / '2027' / 'meta.json').read_text(encoding='utf-8'))
        meta['label'] = 'Panduan uji 2027'
        (self.tmp / '2027' / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')

    def test_loads_every_valid_year(self):
        years = M.load_years(self.tmp)
        self.assertEqual(sorted(years), [2026, 2027])
        self.assertEqual(years[2027]['label'], 'Panduan uji 2027')
        self.assertEqual(years[2027]['offset'], 15)

    def test_incomplete_year_is_skipped_with_warning(self):
        broken = self.tmp / '2028'; broken.mkdir()
        (broken / 'rules.json').write_text(json.dumps({'PF': {'name': 'PF'}}), encoding='utf-8')
        with self.assertLogs('bima', 'WARNING') as logs:
            years = M.load_years(self.tmp)
        self.assertNotIn(2028, years)
        self.assertIn('PDF panduan tidak ditemukan', '\n'.join(logs.output))
        self.assertIn('kunci pages', '\n'.join(logs.output))

    def test_bad_page_and_weight_detected(self):
        rules = json.loads((self.tmp / '2027' / 'rules.json').read_text(encoding='utf-8'))
        rules['PF']['pages'] = [99999]; rules['PF']['rubric'][0][2] += 1
        (self.tmp / '2027' / 'rules.json').write_text(json.dumps(rules), encoding='utf-8')
        data, problems = M.load_year(self.tmp / '2027')
        self.assertIsNone(data)
        self.assertTrue(any('halaman di luar' in p for p in problems))
        self.assertTrue(any('bobot' in p for p in problems))

    def test_non_year_folders_ignored(self):
        (self.tmp / 'arsip').mkdir()
        self.assertEqual(sorted(M.load_years(self.tmp)), [2026, 2027])

    def test_app_uses_selected_year(self):
        years = M.load_years(self.tmp)
        with mock.patch.object(M, 'YEARS', years), mock.patch.object(M, 'LATEST', 2027):
            M.sources.cache_clear(); M.template_instructions.cache_clear()
            try:
                self.assertIn('Panduan uji 2027', M.sources('PF', 2027))
                self.assertIn('Panduan uji 2027', M.sources('PF'))  # default = tahun terbaru
                self.assertNotIn('Panduan uji 2027', M.sources('PF', 2026))
                cfg = TestClient(M.app).get('/api/config').json()
                self.assertEqual([y['year'] for y in cfg['years']], [2027, 2026])
                self.assertEqual(cfg['latest'], 2027)
            finally:
                M.sources.cache_clear(); M.template_instructions.cache_clear()

    def test_unknown_year_and_scheme_rejected(self):
        for bad in ('2030', 'abc'):
            with self.assertRaises(HTTPException) as e: M.guide_year(bad)
            self.assertEqual(e.exception.status_code, 400)
        with self.assertRaises(HTTPException): M.rules_for('XYZ', 2026)

    def test_review_rejects_unavailable_year(self):
        res = TestClient(M.app).post('/api/review', data={'scheme': 'PF', 'consent': 'yes', 'year': '2030'},
                                     files={'proposal': ('p.pdf', b'%PDF-1.4', 'application/pdf')})
        self.assertEqual(res.status_code, 400)
        self.assertIn('2030', res.json()['detail'])

if __name__ == '__main__':
    unittest.main()
