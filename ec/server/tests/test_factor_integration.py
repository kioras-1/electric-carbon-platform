import unittest
import test_selected_platform as host

APP=host.module

class FactorIntegrationTests(unittest.TestCase):
    def setUp(self):
        APP.users_db={name+'@example.com':dict(id=name,email=name+'@example.com',username=name,role=role,status='approved',password='Testpass123') for name,role in [('admin','admin'),('alice','user'),('bob','user')]}
        self.client=APP.app.test_client();self.manager=APP.FACTOR_MANAGER
        with APP.app.app_context():self.headers={name:{'Authorization':'Bearer '+APP.create_access_token(identity=name+'@example.com')} for name in ('admin','alice','bob')}
    def test_jwt_and_server_roles(self):
        for path in ('/session','/datasets','/runs','/samples/manifest'):
            self.assertEqual(self.client.get('/api/carbon-factor'+path).status_code,401)
        self.assertEqual(self.client.get('/api/carbon-factor/samples',headers=self.headers['alice']).status_code,403)
        with APP.app.app_context():forged={'Authorization':'Bearer '+APP.create_access_token(identity='alice@example.com',additional_claims={'role':'admin'})}
        self.assertEqual(self.client.get('/api/carbon-factor/samples',headers=forged).status_code,403)
        self.assertFalse(self.client.get('/api/carbon-factor/session',headers=forged).json['data']['is_admin'])
        APP.users_db['alice@example.com']['status']='pending'
        self.assertEqual(self.client.get('/api/carbon-factor/datasets',headers=self.headers['alice']).status_code,403)
    def test_task_ownership_all_views_and_legacy_admin_scope(self):
        from factor.jobs.pipeline import snapshot
        from factor.knowledge.store import Store
        from factor.attributes.repository import read_snapshot
        from factor.contracts import read_contract
        settings=APP.app.extensions['carbon_factor_settings'];store=self.manager.store
        query=read_contract(settings.resource_dir,'api-v1.json')['query_example']
        data=read_snapshot(Store(settings.data_dir/'knowledge.sqlite3',settings.resource_dir),query['dataset_id'],query['dataset_version'])
        frozen=snapshot(settings,data)
        legacy,_=store.create('local-development',query,frozen,'test-legacy-owner')
        row,_=store.create('alice@example.com',query,frozen)
        prefix='/api/carbon-factor/runs/'+row['id']
        for suffix in ('','/presentation','/export'):
            self.assertEqual(self.client.get(prefix+suffix,headers=self.headers['alice']).status_code,200)
            self.assertEqual(self.client.get(prefix+suffix,headers=self.headers['bob']).status_code,404)
            self.assertEqual(self.client.get(prefix+suffix,headers=self.headers['admin']).status_code,200)
        self.assertEqual(self.client.post(prefix+'/cancel',json={},headers=self.headers['bob']).status_code,404)
        self.assertEqual(self.client.post(prefix+'/cancel',json={},headers=self.headers['alice']).json['data']['state'],'cancelled')
        bob=self.client.get('/api/carbon-factor/runs',headers=self.headers['bob']).json['data']['runs']
        self.assertFalse(any(r['id']==row['id'] for r in bob))
        self.assertEqual(self.client.get('/api/carbon-factor/runs/'+legacy['id'],headers=self.headers['alice']).status_code,404)
    def test_a2_paths_page_entry_and_request_limits(self):
        settings=APP.app.extensions['carbon_factor_settings']
        self.assertEqual(settings.data_dir.resolve(),(__import__('pathlib').Path(APP.SERVER_ROOT)/'factor_resources/data').resolve())
        self.assertEqual(self.manager.store.path.parent.resolve(),(__import__('pathlib').Path(APP.DATA_DIR)/'factor').resolve())
        for path in ('/spatiotemporal-carbon-factor.html','/factor-assets/foundation.js','/factor-assets/foundation.css','/js/factor-session.js'):
            response=self.client.get(path);self.assertEqual(response.status_code,200);response.close()
        response=self.client.get('/dashboard.html');page=response.get_data(as_text=True);response.close()
        self.assertIn('spatiotemporal-carbon-factor.html',page.split('id="knowledgeSection"')[1].split('</section>')[0])
        self.assertIn('碳排放因子计算',page)
        self.assertEqual(self.client.post('/api/carbon-factor/runs',data='x'*20000,content_type='application/json',headers=self.headers['alice']).status_code,413)

if __name__=='__main__':unittest.main()
