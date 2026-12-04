import unittest,tempfile,json,threading,urllib.request,urllib.error
from pathlib import Path
from http.server import ThreadingHTTPServer
from rubric import weighted_score,validate_annotation,agreement,WEIGHTS
from generate_dataset import generate
from storage import Store
from app import handler,PUBLIC,PAIRS

def payload():
    return dict(pair_id='pair-001',reviewer='tester',preference='A',rationale='Response A is more accurate.',scores_a={k:5 for k in WEIGHTS},scores_b={k:1 for k in WEIGHTS})
class RubricTests(unittest.TestCase):
    def test_weighted(self): self.assertAlmostEqual(weighted_score(dict(accuracy=5,instruction_following=4,helpfulness=3,clarity=2)),3.9)
    def test_min(self): self.assertEqual(weighted_score({k:1 for k in WEIGHTS}),1)
    def test_max(self): self.assertEqual(weighted_score({k:5 for k in WEIGHTS}),5)
    def test_invalid_scores(self):
        for v in (0,6,True,3.0,'3'):
            with self.subTest(v=v),self.assertRaises(ValueError): weighted_score({k:v for k in WEIGHTS})
    def test_missing_dimension(self):
        with self.assertRaises(ValueError): weighted_score({'accuracy':5})
    def test_valid(self): self.assertEqual(validate_annotation(payload(),{'pair-001'})['rubric_preference'],'A')
    def test_override(self):
        p=payload();p['preference']='B';self.assertTrue(validate_annotation(p,{'pair-001'})['override'])
    def test_tie(self):
        p=payload();p['scores_b']=p['scores_a'];p['preference']='tie';self.assertFalse(validate_annotation(p,{'pair-001'})['override'])
    def test_skip(self):
        p=payload();p['preference']='skip';self.assertFalse(validate_annotation(p,{'pair-001'})['override'])
    def test_bad_fields(self):
        for k,v in [('pair_id','missing'),('reviewer',' '),('preference','C'),('rationale','short')]:
            p=payload();p[k]=v
            with self.subTest(k=k),self.assertRaises(ValueError):validate_annotation(p,{'pair-001'})
    def test_agreement_none(self):self.assertIsNone(agreement([payload()])['agreement'])
    def test_agreement(self):
        a=payload();b=dict(a,reviewer='other');c=dict(a,reviewer='third',preference='B');self.assertEqual(agreement([a,b,c]),{'comparisons':3,'agreement':1/3})
    def test_skip_excluded(self):self.assertEqual(agreement([payload(),dict(payload(),reviewer='b',preference='skip')])['comparisons'],0)
class DataTests(unittest.TestCase):
    def test_count(self):self.assertEqual(len(generate()),150)
    def test_unique(self):self.assertEqual(len({p['id'] for p in generate()}),150)
    def test_balanced(self):self.assertEqual(sum(p['reference']=='A' for p in generate()),75)
    def test_categories(self):self.assertEqual(len({p['category'] for p in generate()}),5)
    def test_reproducibility(self):self.assertEqual(generate(),PAIRS)
    def test_blind(self):self.assertTrue(all('reference' not in p and 'reference_note' not in p for p in PUBLIC))
class StorageTests(unittest.TestCase):
    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'db.sqlite';s=Store(path);s.save(payload());self.assertEqual(Store(path).rows()[0]['preference'],'A')
    def test_upsert(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'db.sqlite');s.save(payload());s.save(dict(payload(),preference='B'));self.assertEqual(len(s.rows()),1);self.assertEqual(s.rows()[0]['preference'],'B')
class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.server=ThreadingHTTPServer(('127.0.0.1',0),handler(Store(Path(self.tmp.name)/'db.sqlite')));self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.url=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def post(self,p):return urllib.request.urlopen(urllib.request.Request(self.url+'/api/annotations',data=json.dumps(p).encode(),headers={'Content-Type':'application/json'}))
    def test_dashboard(self):
        with urllib.request.urlopen(self.url) as response:
            self.assertIn(b'Human Preference Evaluation Studio',response.read())
    def test_pairs(self):
        with urllib.request.urlopen(self.url+'/api/pairs') as response:
            self.assertEqual(len(json.load(response)['pairs']),150)
    def test_save_export(self):
        with self.post(payload()) as response:
            self.assertTrue(json.load(response)['saved'])
        with urllib.request.urlopen(self.url+'/export') as response:
            self.assertEqual(json.loads(response.read())['preference'],'A')
    def test_invalid(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.post({})
        with e.exception as response:
            self.assertEqual(response.code,400)
if __name__=='__main__':unittest.main()
