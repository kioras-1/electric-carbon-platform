import copy
import unittest

import test_selected_platform as host
from dispatch.worker import run_job

APP=host.module


class DispatchIntegrationTests(unittest.TestCase):
    def setUp(self):
        APP.users_db={email:dict(id=email,email=email,username=email.split('@')[0],role=role,status='approved',password='Testpass123')
                      for email,role in [('admin@example.com','admin'),('alice@example.com','user'),('bob@example.com','user')]}
        self.client=APP.app.test_client()
        with APP.app.app_context():
            self.tokens={key:{'Authorization':'Bearer '+APP.create_access_token(identity=key+'@example.com')} for key in ('admin','alice','bob')}
        self.store=APP.app.extensions['dispatch_store']
        self.dataset='sim-20261208-a593452dac84'
        self.body=dict(dataset_id=self.dataset,version=1,scenario_id='scene-00001',model_id='gat-lstm-sim-v1')

    def test_authentication_and_server_side_roles(self):
        for path in ('/graph?dataset_id='+self.dataset,'/models','/runs','/session'):
            self.assertEqual(self.client.get('/api/dispatch'+path).status_code,401)
        for path in ('/datasets/generate','/train-jobs'):
            self.assertEqual(self.client.post('/api/dispatch'+path,json={},headers=self.tokens['alice']).status_code,403)
        with APP.app.app_context():
            forged={'Authorization':'Bearer '+APP.create_access_token(identity='alice@example.com',additional_claims={'role':'admin'})}
        self.assertEqual(self.client.post('/api/dispatch/train-jobs',json={},headers=forged).status_code,403)
        self.assertFalse(self.client.get('/api/dispatch/session',headers=self.tokens['alice']).json['data']['is_admin'])

    def test_owner_admin_and_authenticated_exports(self):
        response=self.client.post('/api/dispatch/runs',json=self.body,headers=self.tokens['alice'])
        self.assertEqual(response.status_code,202);jid=response.json['data']['id']
        run_job(self.store.path,jid)
        own=self.client.get('/api/dispatch/runs/'+jid,headers=self.tokens['alice'])
        self.assertEqual(own.status_code,200);self.assertEqual(own.json['data']['state'],'succeeded')
        self.assertEqual(own.json['data']['owner'],'alice@example.com')
        self.assertEqual(self.client.get('/api/dispatch/runs/'+jid,headers=self.tokens['bob']).status_code,403)
        self.assertEqual(self.client.get('/api/dispatch/runs/'+jid+'/export',headers=self.tokens['bob']).status_code,403)
        self.assertEqual(self.client.get('/api/dispatch/runs/'+jid,headers=self.tokens['admin']).status_code,200)
        self.assertEqual(self.client.get('/api/dispatch/runs/'+jid+'/export',headers=self.tokens['alice']).status_code,200)
        self.assertFalse(any(j['id']==jid for j in self.client.get('/api/dispatch/runs',headers=self.tokens['bob']).json['data']))

    def test_graph_and_workbench_use_versioned_same_source(self):
        query={'dataset_id':self.dataset,'version':1,'scenario_id':'scene-00001'}
        graph=self.client.get('/api/dispatch/graph',query_string=query,headers=self.tokens['alice']).json['data']
        snapshot=self.client.get('/api/dispatch/scenarios/scene-00001',query_string=query,headers=self.tokens['alice']).json['data']['snapshot']
        self.assertEqual(graph['period_records'],snapshot);self.assertEqual(len(graph['nodes']),20)
        data=copy.deepcopy(self.store.get(self.dataset,1));data['version']=77;data['units'][0]['emission']['beta']+=.1
        response=self.client.post('/api/dispatch/datasets',json=data,headers=self.tokens['admin'])
        self.assertIn(response.status_code,(200,201))
        query['version']=77
        graph=self.client.get('/api/dispatch/graph',query_string=query,headers=self.tokens['alice']).json['data']
        self.assertEqual(graph['period_records']['units'][0]['emission']['beta'],data['units'][0]['emission']['beta'])
        for name in ('carbon-tools.html','detailed-knowledge-graph.html'):
            response=self.client.get('/'+name);self.assertIn('dispatch-graph-source.js',response.get_data(as_text=True));response.close()

    def test_new_entry_and_local_resources(self):
        response=self.client.get('/dashboard.html');text=response.get_data(as_text=True);response.close()
        knowledge=text.split('id="knowledgeSection"')[1].split('</section>')[0]
        self.assertIn('low-carbon-dispatch.html',knowledge)
        for path in ('/low-carbon-dispatch.html','/dispatch-assets/workbench.js','/dispatch-assets/capacity-editor.js','/js/dispatch-session.js'):
            response=self.client.get(path);self.assertEqual(response.status_code,200);response.close()
        self.assertEqual(APP.DISPATCH_MANAGER.root.resolve(),__import__('pathlib').Path(APP.SERVER_ROOT).resolve())
