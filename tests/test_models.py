import asyncio, os, unittest
from unittest import mock
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
import app.main as M

def raw(mid, ctx=1000000, prompt='0.000002', completion='0.00001', inp=('text',), out=('text',), params=('max_tokens', 'temperature', 'response_format')):
    return {'id': mid, 'name': mid.title(), 'context_length': ctx, 'pricing': {'prompt': prompt, 'completion': completion},
            'architecture': {'input_modalities': list(inp), 'output_modalities': list(out)}, 'supported_parameters': list(params)}

CATALOG_DATA = {'data': [
    raw('anthropic/claude-sonnet-5.5'),
    raw('anthropic/claude-haiku-5.5', prompt='0.0000001', completion='0.0000005'),
    raw('anthropic/claude-sonnet-5.5:batch'),
    raw('small/model', ctx=32000),
    raw('image/only', out=('image',)),
    raw('openrouter/auto', prompt='-1', completion='-1'),
    raw('cheap/no-json', params=('max_tokens',)),
]}

class FakeResp:
    def __init__(self, status, data, url='https://openrouter.ai/x'):
        self.status_code, self._data = status, data
        self.request = httpx.Request('GET', url)
    def json(self): return self._data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError('err', request=self.request, response=httpx.Response(self.status_code, json=self._data, request=self.request))

def fake_get(key_status=200):
    async def get(self, url, headers=None, **kw):
        if url.endswith('/models'): return FakeResp(200, CATALOG_DATA)
        if url.endswith('/key'): return FakeResp(key_status, {'data': {'limit_remaining': 4.5}} if key_status == 200 else {'error': {'message': 'No auth'}})
        raise AssertionError(url)
    return get

class CatalogTests(unittest.TestCase):
    def setUp(self):
        M.CATALOG.update(at=0.0, models={})
        self.env = mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'OPENROUTER_MODEL': '', 'OPENROUTER_MODELS': ''})
        self.env.start(); self.addCleanup(self.env.stop)
        self.get = mock.patch('app.main.httpx.AsyncClient.get', fake_get()); self.get.start(); self.addCleanup(self.get.stop)
        self.client = TestClient(M.app)

    def test_filter_keeps_only_text_models_with_long_context(self):
        ids = set(asyncio.run(M.model_catalog(force=True)))
        self.assertEqual(ids, {'anthropic/claude-sonnet-5.5', 'anthropic/claude-haiku-5.5', 'cheap/no-json'})

    def test_estimate_and_prices(self):
        m = asyncio.run(M.model_catalog())['anthropic/claude-sonnet-5.5']
        self.assertEqual((m['price_in_per_m'], m['price_out_per_m']), (2.0, 10.0))
        self.assertAlmostEqual(m['estimate_usd'], 0.312)
        self.assertTrue(m['recommended'])

    def test_models_endpoint_lists_recommended_first(self):
        data = self.client.get('/api/models?refresh=1').json()
        self.assertEqual([m['id'] for m in data['models']][:2], ['anthropic/claude-haiku-5.5', 'anthropic/claude-sonnet-5.5'])
        no_json = next(m for m in data['models'] if m['id'] == 'cheap/no-json')
        self.assertFalse(no_json['json'])
        self.assertNotIn('params', no_json)
        self.assertFalse(data['restricted'])

    def test_env_allowlist_restricts(self):
        with mock.patch.dict(os.environ, {'OPENROUTER_MODELS': 'anthropic/claude-haiku-5.5'}):
            data = self.client.get('/api/models').json()
            self.assertEqual([m['id'] for m in data['models']], ['anthropic/claude-haiku-5.5'])
            with self.assertRaises(HTTPException) as e:
                asyncio.run(M.pick_model('anthropic/claude-sonnet-5.5'))
            self.assertEqual(e.exception.status_code, 400)

    def test_unknown_model_rejected(self):
        with self.assertRaises(HTTPException) as e:
            asyncio.run(M.pick_model('small/model'))
        self.assertIn('Sinkronkan', e.exception.detail)

    def test_verify_ok(self):
        res = self.client.post('/api/verify', json={'model': 'anthropic/claude-sonnet-5.5'})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body['ok']); self.assertEqual(body['limit_remaining'], 4.5)
        self.assertNotIn('k', [v for v in body.values() if isinstance(v, str)])

    def test_verify_bad_key(self):
        with mock.patch('app.main.httpx.AsyncClient.get', fake_get(401)):
            res = self.client.post('/api/verify', json={'model': 'anthropic/claude-sonnet-5.5'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('API key ditolak', res.json()['detail'])

    def test_verify_without_key(self):
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': ''}):
            res = self.client.post('/api/verify', json={'model': 'anthropic/claude-sonnet-5.5'})
        self.assertEqual(res.status_code, 503)

    def test_review_rejects_unlisted_model_before_reading_files(self):
        res = self.client.post('/api/review', data={'scheme': 'PF', 'consent': 'yes', 'model': 'small/model'},
                               files={'proposal': ('p.pdf', b'%PDF-1.4', 'application/pdf')})
        self.assertEqual(res.status_code, 400)

class FitParamsTests(unittest.TestCase):
    P = {'max_tokens': 1000, 'temperature': 0.1, 'response_format': {'type': 'json_object'}, 'reasoning': {'effort': 'low'}}
    def test_drops_unsupported(self):
        self.assertEqual(M.fit_params(self.P, ['max_tokens']), {'max_tokens': 1000})
    def test_structured_outputs_keeps_json_mode(self):
        self.assertIn('response_format', M.fit_params(self.P, ['structured_outputs']))
    def test_unknown_support_keeps_all(self):
        self.assertEqual(M.fit_params(self.P, None), self.P)

if __name__ == '__main__':
    unittest.main()
