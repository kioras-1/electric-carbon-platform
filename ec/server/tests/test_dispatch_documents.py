import io
import json
import os
import unittest
from pathlib import Path
import test_selected_platform as host
from dispatch.document_import import preview,parse_text
from dispatch.knowledge.store import scenario_snapshot

ROOT=Path(host.module.SERVER_ROOT)/'dispatch_resources'
DATA=json.loads((ROOT/'default-simulation.json').read_text(encoding='utf-8'))

class DocumentImportTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows local OCR')
    def test_image_and_scanned_pdf_ocr_preview(self):
        import fitz
        snap=scenario_snapshot(DATA,'scene-00014')
        content=(ROOT/'examples/unit_derating.png').read_bytes()
        result=preview(content,'unit_derating.png',snap)
        self.assertEqual(result['overrides']['demand_kwh'],snap['scenario']['demand_kwh'])
        self.assertEqual(len(result['overrides']['unit_limits']),12)
        for row in snap['unit_periods']:
            self.assertEqual(result['overrides']['unit_limits'][row['unit_id']]['max_energy_kwh'],row['max_energy_kwh'])
        with fitz.open() as doc:
            page=doc.new_page(width=900,height=960);page.insert_image(page.rect,stream=content)
            result=preview(doc.tobytes(),'scan.pdf',snap)
        self.assertIn('OCR',result['method'])
        self.assertEqual(result['overrides']['demand_kwh'],snap['scenario']['demand_kwh'])

    def test_pdf_word_and_text_preserve_fields(self):
        for filename,sid in [('normal.pdf','scene-00011'),('peak.docx','scene-00012'),('infeasible.txt','scene-00015')]:
            with self.subTest(file=filename):
                snap=scenario_snapshot(DATA,sid)
                result=preview((ROOT/'examples'/filename).read_bytes(),filename,snap)
                self.assertEqual(result['overrides']['demand_kwh'],snap['scenario']['demand_kwh'])
                self.assertEqual(len(result['overrides']['unit_limits']),12)
                self.assertEqual(len(result['overrides']['plant_limits']),3)
                for row in snap['unit_periods']:
                    self.assertEqual(result['overrides']['unit_limits'][row['unit_id']]['max_energy_kwh'],row['max_energy_kwh'])

    def test_unknown_and_ambiguous_fields_do_not_invent_data(self):
        snap=scenario_snapshot(DATA,'scene-00011')
        self.assertEqual(parse_text('普通说明文件，无调度字段',snap)['overrides'],{})
        result=parse_text('demand_kwh = 100\ndemand_kwh = 200\nunit-01-wind 0 209.1 39',snap)
        self.assertNotIn('demand_kwh',result['overrides'])
        self.assertNotIn('unit_limits',result['overrides'])
        self.assertGreater(len(result['warnings']),0)
        with self.assertRaises(ValueError):preview(b'x','old.doc',snap)

    def test_authenticated_preview_and_example_download(self):
        app=host.module
        app.users_db={'reader@example.com':dict(role='user',status='approved',username='reader')}
        with app.app.app_context():headers={'Authorization':'Bearer '+app.create_access_token(identity='reader@example.com')}
        client=app.app.test_client()
        self.assertEqual(client.get('/api/dispatch/examples').status_code,401)
        self.assertEqual(client.get('/api/dispatch/examples',headers=headers).status_code,200)
        response=client.get('/api/dispatch/examples/normal.pdf',headers=headers);self.assertEqual(response.status_code,200);response.close()
        response=client.post('/api/dispatch/documents/preview',headers=headers,data={'dataset_id':DATA['dataset_id'],'version':'1','scenario_id':'scene-00011','file':(io.BytesIO((ROOT/'examples/normal.pdf').read_bytes()),'normal.pdf')})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['data']['overrides']['demand_kwh'],DATA['scenarios'][10]['demand_kwh'])
