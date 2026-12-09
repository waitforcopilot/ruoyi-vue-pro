"""Offline controller contract / XLSX tests; never connect to a service."""
import io
import json
import re
from pathlib import Path
import tempfile
import unittest
from openpyxl import Workbook
from smoke_prd_project import EXPECTED, REQ, load_project, run_project, verify_result


class ProjectPRD(unittest.TestCase):
    def setUp(self):
        self.f={'project_id':76,'project_name':'TEST PW PRD unit','project_key':'TEST_PW_PRD_UNIT',
                'confirm_empty_project_id':76}
        self.project={'id':76,'name':self.f['project_name'],'projectKey':self.f['project_key']}
        self.rows=[dict(id=i+1,code=code,templateItemId=code,projectId=76,scopeDecision='CANDIDATE')
                   for i,code in enumerate(sorted(EXPECTED))]
        self.steps=[]

    def probe(self,bad=None):
        n=0
        def result(path,data=None,method=None):
            nonlocal n
            self.steps.append((path,method))
            if path.endswith('requirement-project/list'):
                return [self.project] if bad!='unseen' else []
            self.assertTrue(path.endswith('?projectId=76'))
            if '/initialize?' in path:
                self.assertEqual((data,method),({},'POST'))
                if bad=='denied': raise RuntimeError('TEST permission refused')
                n+=1
                return 46 if n==1 else int(bad=='repeat')
            if n==0: return self.rows[:1] if bad=='not_empty' else []
            rows=[dict(r) for r in self.rows]
            if bad=='mixed': rows[0]['projectId']=75
            if bad=='duplicate': rows[-1]=rows[0]
            if bad=='wrong_template': rows[0]['templateItemId']='OTHER'
            if bad=='wrong_code': rows[0].update(code='X',templateItemId='X')
            if bad=='wrong_scope': rows[0]['scopeDecision']='REMOVED'
            if bad=='unstable' and n==2: rows[0]['id']=999
            return rows
        def call(path):
            self.steps.append((path,None))
            self.assertEqual(path,REQ+'/export?projectId=76')
            book=Workbook(); sheet=book.active; sheet.title='评审清单'
            sheet.append(['项目编号','需求编号'])
            for row in self.rows: sheet.append([75 if bad=='wrong_book' else 76,row['code']])
            f=io.BytesIO();book.save(f);book.close()
            return f.getvalue()
        return run_project(self.f,result,call)

    def test_exact_committed_catalog_and_idempotent_project_export(self):
        sql=Path(__file__).resolve().parents[2]/'sql/mysql/upgrade/20261019-hrm-requirement-workbench.sql'
        codes=re.findall(r"SELECT 'DEFAULT','([A-Z]+-\d+)',1,'\1'",sql.read_text())
        self.assertEqual(len(codes),46)
        self.assertEqual(EXPECTED,set(codes))
        facts=self.probe()
        self.assertTrue(facts['passed'])
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'facts.json'
            with self.assertRaises(OSError): verify_result(path,76)
            path.write_text(json.dumps(facts)); verify_result(path,76)
            for changed in ({'passed':1},{'candidateCount':43},{'projectId':77},{'repeatAdded':False}):
                path.write_text(json.dumps({**facts,**changed}))
                with self.assertRaises(ValueError): verify_result(path,76)
        self.assertEqual([p for p,m in self.steps if m=='POST'],[REQ+'/initialize?projectId=76']*2)

    def test_bad_evidence_and_authority_never_pass(self):
        for bad in ('unseen','not_empty','denied','mixed','duplicate','wrong_template','wrong_code',
                    'wrong_scope','unstable','repeat','wrong_book'):
            self.steps=[]
            with self.subTest(bad=bad),self.assertRaises((ValueError,RuntimeError)):
                self.probe(bad)
            if bad in ('unseen','not_empty'):
                self.assertFalse(any(m=='POST' for _,m in self.steps))
            if bad=='denied':
                self.assertEqual(sum(m=='POST' for _,m in self.steps),1) # No automatic grant, retry or legacy path

    def test_fixture_matches_dedicated_role_and_project(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture'
            fixture=dict(isolated_test_environment=True,api_url='http://127.0.0.1:48080/admin-api',tenant_id=1,
                         cases={'smoke_prd':self.f,'review':{'project_id':7}},
                         accounts={'prd':dict(username='hrmpw_prd',password_env='HRM_PW_PRD')})
            def attempt():
                p.write_text(json.dumps(fixture));p.chmod(0o600)
                return load_project(p,fixture['api_url'],'1')
            self.assertEqual(attempt()[0],self.f)
            for field,val in [('confirm_empty_project_id',True),('project_key','PROD'),('project_name','Existing')]:
                old=self.f[field];self.f[field]=val
                with self.assertRaises(ValueError): attempt()
                self.f[field]=old
            fixture['cases']['review']['project_id']=76
            with self.assertRaises(ValueError): attempt()
            fixture['cases']['review']['project_id']=7
            fixture['accounts']['prd']['username']='admin'
            with self.assertRaises(ValueError): attempt()
