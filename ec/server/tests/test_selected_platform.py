"""Regression checks for module removal and the retained business paths."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
TEMP = tempfile.TemporaryDirectory()
CONFIG = Path(TEMP.name) / 'app-config.json'
CONFIG.write_text(json.dumps({
    'server': {'jwt_secret': 'test-only-secret-with-at-least-32-bytes'},
    'storage': {'data_dir': TEMP.name, 'uploads_dir': TEMP.name}
}), encoding='utf-8')
os.environ['EC_CONFIG_FILE'] = str(CONFIG)
spec = importlib.util.spec_from_file_location('selected_app', ROOT / 'server/app.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SelectedPlatformTests(unittest.TestCase):
    def setUp(self):
        module.users_db = {
            'admin@example.com': {'id': 'admin', 'email': 'admin@example.com',
                'username': 'Admin', 'password': 'Testpass123', 'role': 'admin',
                'status': 'approved', 'is_super_admin': True},
            'user@example.com': {'id': 'user', 'email': 'user@example.com',
                'username': 'User', 'password': 'Testpass123', 'role': 'user',
                'status': 'approved', 'is_super_admin': False}
        }
        for account in module.users_db.values():
            account['created_at'] = '2026-12-02T00:00:00'
        module.save_users_data()
        self.client = module.app.test_client()
        with module.app.app_context():
            self.admin = {'Authorization': 'Bearer ' + module.create_access_token(identity='admin@example.com')}
            self.user = {'Authorization': 'Bearer ' + module.create_access_token(identity='user@example.com')}

    def test_health_and_all_retained_pages(self):
        self.assertEqual(self.client.get('/api/').status_code, 200)
        for page in (ROOT / 'client').glob('*.html'):
            with self.subTest(page=page.name):
                response = self.client.get('/' + page.name)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_removed_modules_have_no_routes_or_pages(self):
        for path in ['/documents.html', '/knowledge.html', '/electric-root-cause.html',
                     '/low-carbon-dispatch-overview.html', '/config-management.html',
                     '/api/documents', '/api/knowledge/qa', '/api/admin/config']:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post('/api/knowledge/qa', json={'question': 'x'}).status_code, 405)

    def test_login_user_list_and_permissions(self):
        login = self.client.post('/api/login', json={'email': 'admin@example.com', 'password': 'Testpass123'})
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.json['token'])
        self.assertEqual(self.client.get('/api/users').status_code, 401)
        self.assertEqual(self.client.get('/api/users', headers=self.user).status_code, 403)
        response = self.client.get('/api/users', headers=self.admin)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('Testpass123', response.get_data(as_text=True))

    def test_registration_approval_role_reset_and_delete(self):
        response = self.client.post('/api/register', json={
            'email': 'new@example.com', 'password': 'Newpass123', 'username': 'New'})
        self.assertEqual(response.status_code, 201)
        user_id = module.users_db['new@example.com']['id']
        self.assertEqual(self.client.post('/api/login', json={
            'email': 'new@example.com', 'password': 'Newpass123'}).status_code, 403)
        self.assertEqual(self.client.post(f'/api/users/{user_id}/approve', headers=self.admin).status_code, 200)
        self.assertEqual(self.client.put(f'/api/users/{user_id}/role', json={'role': 'admin'}, headers=self.admin).status_code, 200)
        self.assertEqual(self.client.put(f'/api/users/{user_id}/role', json={'role': 'user'}, headers=self.admin).status_code, 200)
        self.assertEqual(self.client.post(f'/api/users/{user_id}/reset-password', headers=self.admin).status_code, 200)
        self.assertEqual(self.client.delete(f'/api/users/{user_id}', headers=self.admin).status_code, 200)
        self.assertNotIn('new@example.com', module.users_db)

    def test_own_password_and_protected_super_admin(self):
        response = self.client.post('/api/users/change-password', headers=self.user,
            json={'old_password': 'Testpass123', 'new_password': 'Changedpass123'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.post('/api/login', json={
            'email': 'user@example.com', 'password': 'Changedpass123'}).status_code, 200)
        self.assertNotEqual(self.client.delete('/api/users/admin', headers=self.admin).status_code, 200)

    def test_carbon_calculation_and_authentication(self):
        cases = [
            ('coal-transport', {'standard_coal_consumption': .3, 'conversion_factor': .75}),
            ('transport-emission', {'coal_transport_amount': .4, 'highway_ratio': 100,
                'highway_distance': 100, 'highway_fuel_consumption': .01}),
            ('combustion-emission', {'coal_consumption': 1, 'carbon_content': 70}),
            ('ash-handling', {'coal_amount': .4, 'ash_content': 15}),
            ('total-consumption', {'combustion_co2': 10, 'ash_transport_co2': 2})]
        for endpoint, body in cases:
            path = '/api/calculate/' + endpoint
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.client.post(path, json=body).status_code, 401)
                response = self.client.post(path, json=body, headers=self.user)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json['success'])
        coal = self.client.post('/api/calculate/coal-transport', json=cases[0][1], headers=self.user)
        self.assertEqual(coal.json['result']['coal_transport_amount'], .4)
        invalid = self.client.post('/api/calculate/coal-transport', json={'standard_coal_consumption': -1}, headers=self.user)
        self.assertEqual(invalid.status_code, 400)

    def test_prediction_multipart_contract_and_upstream_errors(self):
        def upstream(url, **kwargs):
            self.assertEqual(url, module.PREDICTION_ENDPOINT_BASE.rstrip('/') + '/predict')
            self.assertEqual(kwargs['data'], {'target_columns': '["power"]', 'horizon': '24', 'time_column': 'time'})
            self.assertIn(b'power', kwargs['files']['file'][1].read())
            return Mock(status_code=200, json=lambda: {'predictions': [{'value': 2}]})
        with patch.object(module.requests, 'post', side_effect=upstream):
            response = self.client.post('/api/predict', data={
                'file': (io.BytesIO(b'time,power\n1,2\n'), 'sample.csv'),
                'target_columns': '["power"]', 'horizon': '24', 'time_column': 'time'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('predictions', response.json)
        self.assertEqual(self.client.post('/api/predict').status_code, 400)
        with patch.object(module.requests, 'post', side_effect=module.requests.ConnectionError('offline')):
            response = self.client.post('/api/predict', data={'file': (io.BytesIO(b'x\n1'), 'sample.csv')})
        self.assertEqual(response.status_code, 502)


if __name__ == '__main__':
    unittest.main()
