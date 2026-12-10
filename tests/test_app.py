import asyncio, base64, os, unittest
from unittest import mock
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.main import app, ai_review, norm, sources

def basic(user, password):
    return b'Basic ' + base64.b64encode(f'{user}:{password}'.encode('utf-8'))

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_non_ascii_header_returns_401_not_500(self):
        with mock.patch.dict(os.environ, {'APP_USER': 'reviewer', 'APP_PASSWORD': 'rahasia'}):
            res = self.client.get('/api/config', headers={'Authorization': 'Basic é'.encode('latin-1')})
        self.assertEqual(res.status_code, 401)

    def test_non_ascii_password_works(self):
        with mock.patch.dict(os.environ, {'APP_USER': 'reviewer', 'APP_PASSWORD': 'kunci-ü-ß'}):
            ok = self.client.get('/api/config', headers={'Authorization': basic('reviewer', 'kunci-ü-ß')})
            bad = self.client.get('/api/config', headers={'Authorization': basic('reviewer', 'salah')})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(bad.status_code, 401)

    def test_health_without_auth(self):
        with mock.patch.dict(os.environ, {'APP_PASSWORD': 'rahasia'}):
            self.assertEqual(self.client.get('/health').status_code, 200)

class SourceTests(unittest.TestCase):
    def test_sources_cached(self):
        self.assertIs(sources('PF'), sources('PF'))

    def test_pf_includes_general_rules_and_output_definitions(self):
        g = norm(sources('PF'))
        for phrase in ['Nomor Induk Dosen Khusus', 'Web of Science, Scopus, atau PubMed', 'Anggota tim peneliti adalah']:
            self.assertIn(norm(phrase), g)

class JsonModeTests(unittest.TestCase):
    def run_review(self, env):
        fake = mock.Mock()
        fake.raise_for_status = mock.Mock()
        fake.json = mock.Mock(return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': '{"summary":"x","findings":[],"scores":[]}'}}]})
        post = mock.AsyncMock(return_value=fake)
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'OPENROUTER_MODEL': 'm', **env}), \
             mock.patch('app.main.httpx.AsyncClient.post', post):
            result = asyncio.run(ai_review('PKM', 'proposal', 'panduan'))
        return post.call_args.kwargs['json'], result

    def test_json_mode_default_on(self):
        payload, result = self.run_review({})
        self.assertEqual(payload['response_format'], {'type': 'json_object'})
        self.assertEqual(result['summary'], 'x')

    def test_json_mode_can_be_disabled(self):
        payload, _ = self.run_review({'OPENROUTER_JSON_MODE': '0'})
        self.assertNotIn('response_format', payload)

class GenerationSettingsTests(unittest.TestCase):
    CLEAN = {'AI_MAX_TOKENS': '', 'AI_REASONING_EFFORT': '', 'AI_TEMPERATURE': ''}

    def call(self, env, finish='stop'):
        fake = mock.Mock()
        fake.raise_for_status = mock.Mock()
        fake.json = mock.Mock(return_value={'choices': [{'finish_reason': finish, 'message': {'content': '{"summary":"x","findings":[],"scores":[]}'}}]})
        post = mock.AsyncMock(return_value=fake)
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'OPENROUTER_MODEL': 'm', **self.CLEAN, **env}), \
             mock.patch('app.main.httpx.AsyncClient.post', post):
            asyncio.run(ai_review('PKM', 'proposal', 'panduan'))
        return post.call_args.kwargs['json']

    def error(self, env, finish='stop'):
        with self.assertRaises(HTTPException) as cm:
            self.call(env, finish)
        return cm.exception

    def test_defaults(self):
        p = self.call({})
        self.assertEqual(p['max_tokens'], 64000)
        self.assertEqual(p['temperature'], 0.1)
        self.assertNotIn('reasoning', p)

    def test_custom_values(self):
        p = self.call({'AI_MAX_TOKENS': '64000', 'AI_REASONING_EFFORT': 'Low', 'AI_TEMPERATURE': '0'})
        self.assertEqual(p['max_tokens'], 64000)
        self.assertEqual(p['reasoning'], {'effort': 'low'})
        self.assertEqual(p['temperature'], 0.0)

    def test_temperature_none_omits_parameter(self):
        self.assertNotIn('temperature', self.call({'AI_TEMPERATURE': 'none'}))

    def test_invalid_values_give_clear_errors(self):
        self.assertIn('bilangan bulat', self.error({'AI_MAX_TOKENS': '32k'}).detail)
        self.assertIn('antara 1000 dan 128000', self.error({'AI_MAX_TOKENS': '500000'}).detail)
        self.assertIn('AI_REASONING_EFFORT', self.error({'AI_REASONING_EFFORT': 'super'}).detail)
        self.assertIn('AI_TEMPERATURE', self.error({'AI_TEMPERATURE': 'dingin'}).detail)

    def test_truncation_mentions_setting(self):
        e = self.error({'AI_MAX_TOKENS': '8000'}, finish='length')
        self.assertEqual(e.status_code, 502)
        self.assertIn('AI_MAX_TOKENS=8000', e.detail)

if __name__ == '__main__':
    unittest.main()
