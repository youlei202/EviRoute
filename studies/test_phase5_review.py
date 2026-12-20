"""Unit tests only. Example votes never leave temporary directories."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from phase5_review import HEADER, SOURCE, load, reconcile, validate
from phase5_review_pairs import analyze, summarize


class ReviewTest(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'example.csv'
        self.example={'id':'example','first':'1','F':'1','cited':'1',
                      'supporting_tool_ids':'1','reason':'test'}
        self.packet={'example':{'citations':[1], 'observations':[
                {'id':1,'result':{'ok':True}}, {'id':2,'result':{'ok':False}}]}}

    def form(self,*rows):
        with self.path.open('w') as f:
            w=csv.DictWriter(f,fieldnames=HEADER)
            w.writeheader()
            w.writerows(rows)
        return validate(self.path,self.packet)

    def test_invalid(self):
        self.assertEqual(self.form(self.example)['example'],self.example)
        for change in [dict(id='other'),dict(reason=''),dict(F='0'),dict(cited=''),
                       dict(supporting_tool_ids='2'),dict(supporting_tool_ids='1 1')]:
            with self.assertRaises(ValueError):
                self.form(dict(self.example,**change))
        with self.assertRaises(ValueError):
            self.form(self.example,self.example)
        with self.assertRaises(ValueError):
            self.form()
        self.packet['example']['citations']=[2]
        with self.assertRaises(ValueError):
            self.form(self.example)

    def merge_example(self,second,valid=True):
        flags=['first','F','citations_ok','Y']
        r={'pending':flags,'lower':dict.fromkeys(flags,False),'upper':dict.fromkeys(flags,True)}
        for k in ('lower','upper'):
            r[k].update(decision_ok=True,valid_ok=valid,Y=valid and r[k]['Y'])
        votes={'1':{'a':dict(self.example,id='a')},'2':{'b':dict(self.example,id='b',**second)}}
        audit=reconcile({'test':r},{'1':{'a':'test'},'2':{'b':'test'}},votes)
        return r,audit

    def test_no_inference_from_unresolved_citation(self):
        for value,expected in [('0','disagree'),('?','uncertain')]:
            r,audit=self.merge_example({'cited':value})
            self.assertEqual(audit[-1]['status'],expected)
            self.assertEqual(r['pending'],['citations_ok','Y'])
            self.assertTrue(r['lower']['F'])
            self.assertFalse(r['lower']['Y'])
            self.assertTrue(r['upper']['Y'])

    def test_success_requires_decision_and_set(self):
        for valid in (False,True):
            r,audit=self.merge_example({},valid)
            self.assertFalse(r['pending'])
            self.assertEqual(r['lower']['Y'],valid)
            self.assertTrue(all(row['status']=='agree' for row in audit))

    def test_boundaries(self):
        scores,keys,queues=load()
        with self.assertRaises(ValueError):
            validate(SOURCE/'review1/decisions.csv',queues['1'])
        pairs=analyze(scores)
        totals=summarize(pairs)
        self.assertEqual([r['n'] for r in totals],[27,27,42,42])
        self.assertEqual([r['both_F_C_wins_Y_low'] for r in totals],[2,2,3,1])
        self.assertEqual([r['C_alone_F_and_Y_low'] for r in totals],[0]*4)
        with (SOURCE/'pairs.csv').open() as f:
            prior={(r['state'],r['model'],r['seed']):r for r in csv.DictReader(f) if r['style']=='equivalent'}
        for r in pairs:
            before=prior[r['state'],r['model'],r['seed']]
            for arm in ('B','C'):
                k=arm+'_alone_F_and_Y'
                self.assertEqual(before[k],str(r[k+'_low']) if r[k+'_low']==r[k+'_high'] else '0–1')


if __name__=='__main__':
    unittest.main()
