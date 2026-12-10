import asyncio, json, os, unittest
from unittest import mock
import fitz
from fastapi.testclient import TestClient
from app.main import app, ai_review, count_words, haystack, quote_found, render_pdf, validate, word_checks

PROPOSAL = ('Ringkasan. Penelitian ini bertujuan mengembangkan model prediksi banjir berbasis citra satelit. '
            'Gambar 5. Diagram alir penelitian\n'
            'Metode ini sangat eﬁsien – menurut “uji” lapangan kami. '
            'Tim kami melakukan pene-\nlitian lapangan di pesisir utara Sumatra.')
GUIDE = 'besaran dana penelitian per tahun Maksimal Rp150.000.000 untuk skema PF'
P = haystack(PROPOSAL)

class QuoteMatchingTests(unittest.TestCase):
    def test_unique_short_phrase_accepted(self):
        self.assertTrue(quote_found('Gambar 5. Diagram alir penelitian', P))

    def test_short_phrase_rejected_when_not_unique(self):
        twice = haystack(PROPOSAL + ' Gambar 5. Diagram alir penelitian')
        self.assertFalse(quote_found('Gambar 5. Diagram alir penelitian', twice))

    def test_ellipsis_segments(self):
        self.assertTrue(quote_found('Penelitian ini bertujuan ... berbasis citra satelit', P))
        self.assertTrue(quote_found('Penelitian ini bertujuan … berbasis citra satelit', P))
        self.assertFalse(quote_found('Penelitian ... satelit', P))
        self.assertFalse(quote_found('Penelitian ini bertujuan ... berbasis citra bulan', P))

    def test_typography_and_ligatures(self):
        self.assertTrue(quote_found('Metode ini sangat efisien - menurut "uji" lapangan kami', P))

    def test_pdf_line_hyphenation(self):
        self.assertTrue(quote_found('melakukan penelitian lapangan di pesisir utara', P))

    def test_surrounding_quotes_and_punctuation(self):
        self.assertTrue(quote_found('"Penelitian ini bertujuan mengembangkan model prediksi banjir."', P))

    def test_commentary_still_rejected(self):
        self.assertFalse(quote_found('Penelitian ini bertujuan mengembangkan model; RAB belum tersedia dalam paket', P))

class ValidationNotesTests(unittest.TestCase):
    def run_validate(self, finding):
        return validate('PF', {'findings': [finding], 'scores': []}, PROPOSAL, GUIDE)['findings'][0]

    def test_model_unverified_with_valid_quote_has_no_note(self):
        f = self.run_validate({'severity': 'unverified', 'evidence': 'Penelitian ini bertujuan mengembangkan model prediksi'})
        self.assertEqual((f['severity'], f['original_severity'], f['verification_note']), ('unverified', 'unverified', ''))
        self.assertEqual(f['evidence_source'], 'proposal')

    def test_demoted_finding_keeps_original_and_explains(self):
        f = self.run_validate({'severity': 'major', 'evidence': 'kalimat karangan yang tidak ada di proposal sama sekali'})
        self.assertEqual((f['severity'], f['original_severity']), ('unverified', 'major'))
        self.assertIn('tidak ditemukan persis', f['verification_note'])

    def test_empty_evidence_note(self):
        f = self.run_validate({'severity': 'minor', 'evidence': ''})
        self.assertEqual(f['severity'], 'unverified')
        self.assertIn('Tidak ada kutipan', f['verification_note'])

    def test_guide_quote_as_evidence(self):
        minor = self.run_validate({'severity': 'minor', 'evidence': 'besaran dana penelitian per tahun Maksimal Rp150.000.000'})
        self.assertEqual((minor['severity'], minor['evidence_source']), ('minor', 'panduan'))
        major = self.run_validate({'severity': 'major', 'evidence': 'besaran dana penelitian per tahun Maksimal Rp150.000.000'})
        self.assertEqual(major['severity'], 'unverified')
        self.assertIn('panduan', major['verification_note'])

    def test_compliant_with_unique_figure_title(self):
        f = self.run_validate({'severity': 'compliant', 'evidence': 'Gambar 5. Diagram alir penelitian'})
        self.assertEqual(f['severity'], 'compliant')

class WordCountTests(unittest.TestCase):
    def test_citations_count_as_one_word(self):
        self.assertEqual(count_words('state of the art [14,18,20] dan [5–10, 12]'), 8)

    def test_word_checks_use_word_processor_count(self):
        w = word_checks('PF', 'A. JUDUL\nModel graf [5,6] untuk tanah\nB. RINGKASAN\nx')[0]
        self.assertEqual(w['words'], 5)

class AiPayloadTests(unittest.TestCase):
    def test_word_counts_sent_to_model(self):
        fake = mock.Mock(); fake.raise_for_status = mock.Mock()
        fake.json = mock.Mock(return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': '{"summary":"x","findings":[],"scores":[]}'}}]})
        post = mock.AsyncMock(return_value=fake)
        counts = [{'section': 'A JUDUL', 'words': 18, 'limit': 20}]
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'OPENROUTER_MODEL': 'm'}), mock.patch('app.main.httpx.AsyncClient.post', post):
            asyncio.run(ai_review('PF', 'proposal', 'panduan', counts))
        content = json.loads(post.call_args.kwargs['json']['messages'][1]['content'])
        self.assertEqual(content['system_word_counts'], counts)

REPORT = {'scheme': 'PF', 'scheme_name': 'Penelitian Fundamental', 'year': 2026, 'model': 'm', 'disclaimer': 'd',
          'summary': 'Ringkasan <script>alert(1)</script>', 'notes': ['catatan'], 'score': None, 'coverage': 90, 'partial_points': 60.0,
          'word_checks': [{'section': 'A JUDUL', 'words': 18, 'template_words': 7, 'limit': 20, 'status': 'Dalam batas indikatif'}],
          'scores': [{'id': '1a', 'title': 'Publikasi', 'weight': 5, 'score': None, 'evidence': '', 'reason': 'r'}],
          'findings': [{'severity': 'unverified', 'original_severity': 'major', 'aspect': 'metode', 'title': 'Judul <b>tebal</b>',
                        'reason': 'alasan', 'evidence': 'bukti', 'evidence_verified': False, 'location': 'l', 'source': 's',
                        'rule_quote': '', 'recommendation': 'saran', 'verification_note': 'catatan verifikasi'}]}

class PdfTests(unittest.TestCase):
    def test_render_pdf_escapes_html(self):
        pdf = render_pdf(REPORT)
        self.assertTrue(pdf.startswith(b'%PDF'))
        with fitz.open(stream=pdf, filetype='pdf') as d:
            text = ' '.join(' '.join(p.get_text() for p in d).split())
        self.assertIn('Judul <b>tebal</b>', text)
        self.assertIn('<script>alert(1)</script>', text)
        self.assertIn('Kutipan tidak cocok (semula: Substansi utama)', text)
        self.assertIn('60.0 dari bobot 90% (sementara)', text)
        self.assertIn('Halaman 1 dari', text)

    def test_endpoint(self):
        client = TestClient(app)
        with mock.patch.dict(os.environ, {'APP_PASSWORD': ''}):
            ok = client.post('/api/report.pdf', json=REPORT)
            bad = client.post('/api/report.pdf', json={'x': 1})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers['content-type'], 'application/pdf')
        self.assertIn('review-PF.pdf', ok.headers['content-disposition'])
        self.assertEqual(bad.status_code, 400)

if __name__ == '__main__':
    unittest.main()

import httpx
from fastapi import HTTPException
from app.main import parse_ai_json

class AiErrorHandlingTests(unittest.TestCase):
    def run_with(self, post):
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'OPENROUTER_MODEL': 'm'}), mock.patch('app.main.httpx.AsyncClient.post', post):
            with self.assertRaises(HTTPException) as cm, self.assertLogs('bima', level='WARNING') as logs:
                asyncio.run(ai_review('PF', 'isi proposal rahasia', 'panduan'))
        self.assertNotIn('isi proposal rahasia', '\n'.join(logs.output))
        return cm.exception

    def response(self, status, body):
        return httpx.Response(status, json=body, request=httpx.Request('POST', 'https://openrouter.ai/api/v1/chat/completions'))

    def test_http_error_message_passed_through(self):
        e = self.run_with(mock.AsyncMock(return_value=self.response(400, {'error': {'message': 'temperature is not supported', 'code': 400}})))
        self.assertEqual(e.status_code, 502)
        self.assertIn('HTTP 400: temperature is not supported', e.detail)

    def test_error_inside_200(self):
        e = self.run_with(mock.AsyncMock(return_value=self.response(200, {'error': {'message': 'Provider returned error', 'metadata': {'raw': 'overloaded'}}})))
        self.assertIn('Provider returned error | overloaded', e.detail)

    def test_timeout_gives_504_with_hint(self):
        e = self.run_with(mock.AsyncMock(side_effect=httpx.ReadTimeout('timeout')))
        self.assertEqual(e.status_code, 504)
        self.assertIn('AI_TIMEOUT', e.detail)

    def test_invalid_json_logged_without_content(self):
        body = {'choices': [{'finish_reason': 'stop', 'message': {'content': 'Maaf, isi proposal rahasia tidak bisa'}}]}
        e = self.run_with(mock.AsyncMock(return_value=self.response(200, body)))
        self.assertIn('JSON', e.detail)

    def test_json_with_surrounding_text(self):
        self.assertEqual(parse_ai_json('Berikut hasilnya:\n{"summary":"x","findings":[]}\nSelesai.')['summary'], 'x')
        self.assertEqual(parse_ai_json('```json\n{"a":1}\n```')['a'], 1)
