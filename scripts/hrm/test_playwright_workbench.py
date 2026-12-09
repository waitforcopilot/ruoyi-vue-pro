"""Read-only tests for opt-in, loopback and fixture boundaries. No live HRM environment."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from playwright_workbench import Harness, load_fixture, loopback_url, main
from playwright_workbench_release import verify_grant, verify_workbook
from playwright_workbench_review import _signed


def config():
    return {
        'isolated_test_environment': True,
        'frontend_url': 'http://127.0.0.1:4173',
        'api_url': 'http://127.0.0.1:48080/admin-api',
        'tenant_id': 1,
        'tenant_name': 'TEST stub, not HRM',
        'accounts': {
            'editor': {'username': 'hrmpw_editor', 'password_env': 'HRM_PW_EDITOR_PASSWORD'},
            'reviewer': {'username': 'hrmpw_reviewer', 'password_env': 'HRM_PW_REVIEWER_PASSWORD'},
        },
        'cases': {'review': {'project_id': 7, 'project_key': 'TEST_PW_R7', 'project_name': 'TEST PW review 7',
                             'review': {'requirement_id': 23, 'editor_id': 11, 'reviewer_id': 12,
                                        'requirement_code': 'TEST-7'}}},
    }


class FixtureTests(unittest.TestCase):
    def test_loopback_only(self):
        self.assertEqual(loopback_url('http://[::1]:8080/'), 'http://[::1]:8080')
        self.assertEqual(loopback_url('http://127.0.0.1:48080/admin-api', api=True),
                         'http://127.0.0.1:48080/admin-api')
        for invalid in ('http://192.0.2.2:4173', 'https://127.0.0.1:4173',
                        'http://localhost:4173', 'http://127.0.0.1', 'http://u:p@127.0.0.1:4173',
                        'http://127.0.0.1:4173/app', 'http://127.0.0.1:4173?x=y'):
            with self.subTest(url=invalid), self.assertRaises(ValueError):
                loopback_url(invalid)

    def test_opt_in_role_names_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.json'
            values = config()
            path.write_text(json.dumps(values))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                load_fixture(path, 'review')
            path.chmod(0o600)
            self.assertEqual(load_fixture(path, 'review'), values)
            for key, unsafe in [('project_key', 'PRODUCTION'), ('project_name', 'Live payroll'),
                                ('project_id', True)]:
                case = values['cases']['review']
                original = case[key]
                case[key] = unsafe
                path.write_text(json.dumps(values))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_fixture(path, 'review')
                case[key] = original
            values['accounts']['reviewer']['username'] = 'hrmpw_editor'
            path.write_text(json.dumps(values))
            with self.assertRaises(ValueError):
                load_fixture(path, 'review')
            values['accounts']['reviewer']['username'] = 'hrmpw_reviewer'
            values['isolated_test_environment'] = False
            path.write_text(json.dumps(values))
            with self.assertRaises(ValueError):
                load_fixture(path, 'review')


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.path = self.base / 'private.json'
        self.value = config()
        self.value['accounts'].update({
            k: {'username':'hrmpw_' + k, 'password_env': 'HRM_PW_' + k.upper()}
            for k in ('publisher', 'exporter')})
        self.value['cases']['release'] = {
            'project_id': 22, 'project_key':'TEST_PW_REL', 'project_name':'TEST PW rel',
            'exporter_user_id': 13, 'exporter_grant_id': 9, 'confirm_revoke_grant': 9,
            'exporter_grant_evidence':'TEST_PW_DISPOSABLE:RUN1'}

    def command(self, case, check=False):
        self.path.write_text(json.dumps(self.value))
        self.path.chmod(0o600)
        argv = ['runner', '--case', case, '--fixture', str(self.path),
                '--evidence-parent', str(self.base)] + (['--check-config'] if check else [])
        with patch('sys.argv', argv):
            return main()

    def test_case_contracts_before_browser(self):
        for case in ('review','release'):
            self.assertEqual(self.command(case, True), 0)
        for case, key, value in [
            ('review','editor_id',12), ('review','reviewer_id',False),
            ('review','requirement_id',0), ('review','requirement_code',' '),
            ('release','exporter_user_id',True), ('release','exporter_grant_id',-1),
            ('release','confirm_revoke_grant',11), ('release','exporter_grant_evidence','BAD'),
            ('release','exporter_grant_evidence','TEST_PW_DISPOSABLE:RUN!')]:
            f = self.value['cases'][case]
            data = f['review'] if case == 'review' else f
            old = data.pop(key)
            with self.subTest(case=case,key=key), patch('playwright_workbench.run_case') as run:
                self.assertEqual(self.command(case,True), 2)
                data[key] = value
                self.assertEqual(self.command(case),2)
                self.assertFalse(run.called)
            data[key] = old
        del self.value['cases']['review']['review']
        self.assertEqual(self.command('review',True),2)

    def test_runtime_classification_and_redaction(self):
        for error,status in [(AssertionError('sensitive'), 'FAILED'), (RuntimeError('sensitive'), 'TOOL_ERROR')]:
            async def failure(args, config, output, progress):
                progress['phase'] = 'workflow'
                raise error
            with patch('playwright_workbench.run_case',failure):
                self.assertEqual(self.command('review'),1)
            records=list(self.base.glob('hrm-pw-*/result.json'))
            self.assertTrue(any(json.loads(p.read_text())['status']==status for p in records))
            self.assertFalse(any('sensitive' in p.read_text() for p in records))

    def test_missing_passwords_and_unreachable_service(self):
        import os
        for values, phase in [({},'credentials'),(
            {'HRM_PW_EDITOR_PASSWORD':'synthetic', 'HRM_PW_REVIEWER_PASSWORD':'synthetic'},
            'service_readiness')]:
            with patch.dict(os.environ,values,clear=True), patch(
                    'playwright_workbench.socket.create_connection', side_effect=ConnectionRefusedError):
                self.assertEqual(self.command('review'),1)
            records=[json.loads(p.read_text()) for p in self.base.glob('hrm-pw-*/result.json')]
            self.assertIn({'case':'review','status':'BLOCKED','passed':False,'phase':phase},records)


class HarnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_allows_only_configured_origins(self):
        values = config()
        h = Harness(None, values, Path('/tmp'))
        for url, allowed in [('http://127.0.0.1:4173/x', True),
                             ('http://127.0.0.1:48080/admin-api/x', True),
                             ('http://127.0.0.1:8080/x', False),
                             ('https://example.invalid/x', False)]:
            route = SimpleNamespace(request=SimpleNamespace(url=url), continue_=AsyncMock(), abort=AsyncMock())
            await h.route(route)
            (route.continue_ if allowed else route.abort).assert_awaited_once()
            (route.abort if allowed else route.continue_).assert_not_awaited()

    async def test_exact_project_triplet_and_no_redirects(self):
        values = config()
        h = Harness(None, values, Path('/tmp'))
        f = values['cases']['review']
        # Playwright Page is hashable; use a value-less hashable stub for context API proof.
        class Page:
            pass
        page = Page()
        page.request = SimpleNamespace(get=AsyncMock())
        h._sessions[page] = 'SYNTHETIC_NOT_A_TOKEN'
        exact = {'id': f['project_id'], 'name': f['project_name'], 'projectKey': f['project_key']}
        for rows, ok in [([exact], True), ([exact, exact], False),
                         ([{**exact, 'projectKey': 'HRM_REAL'}], False),
                         ([{**exact, 'name': 'HRM REAL'}], False),
                         ([{**exact, 'id': 99}], False)]:
            page.request.get.return_value = SimpleNamespace(ok=True,
                json=AsyncMock(return_value={'code': 0, 'data': rows}))
            if ok:
                self.assertEqual(await h.assert_project(page, f), exact)
            else:
                with self.assertRaises(AssertionError):
                    await h.assert_project(page, f)
            self.assertEqual(page.request.get.call_args.kwargs['max_redirects'], 0)
            self.assertEqual(page.request.get.call_args.kwargs['headers']['tenant-id'], '1')


class WorkflowEvidenceTests(unittest.TestCase):
    def test_signature_binds_actor_and_semantic_version(self):
        cfg = {'reviewer_id': 9, 'requirement_id': 11}
        row = {'status': 'CONFIRMED', 'confirmedBy': 9, 'reviewerId': 9,
               'confirmedAt': 'TEST timestamp', 'semanticVersion': 3,
               'confirmedTupleJson': json.dumps({'confirmedBy': 9, 'requirementId': 11,
                                                 'semanticVersion': 3})}
        self.assertTrue(_signed(row, cfg))
        self.assertFalse(_signed({**row, 'semanticVersion': 4}, cfg))
        self.assertFalse(_signed({**row, 'status': 'REVIEWING'}, cfg))

    def test_grant_is_disposable_owned_and_leaf(self):
        marker = 'TEST_PW_DISPOSABLE:UNIT'
        grant = {'projectId': 7, 'id': 50, 'parentGrantId': 8, 'evidence': marker,
                 'actions': 'READ,EXPORT', 'delegableActions': '', 'userId': 9, 'grantVersion': 2}
        members = [{'grant': grant, 'effective': True}]
        self.assertEqual(verify_grant(members, 7, 50, 9, marker), 2)
        for changed in ({'projectId': 8}, {'delegableActions': 'READ'}, {'actions': 'READ'},
                        {'evidence': 'ordinary role grant'}):
            with self.subTest(changed=changed), self.assertRaises(AssertionError):
                verify_grant([{'grant': {**grant, **changed}, 'effective': True}], 7, 50, 9, marker)
        child = {'grant': {'id': 51, 'userId': 10, 'parentGrantId': 50}, 'effective': True}
        with self.assertRaises(AssertionError):
            verify_grant([*members, child], 7, 50, 9, marker)

    def test_archived_test_workbook_identity(self):
        archive = (Path(__file__).resolve().parents[2] / 'docs' /
                   'hrm-payroll-prd04-full-regression-20261024' / 'artifacts' /
                   'snapshot1458-job1460.xlsx')
        evidence = verify_workbook(archive, 153, 'TEST WB completion 20261022 A · 非正式批准', 1458, 266)
        self.assertEqual(len(evidence['data_rows_per_sheet']), 6)
        self.assertEqual(sum(evidence['data_rows_per_sheet'].values()), 4781)
        with self.assertRaises(AssertionError):
            verify_workbook(archive, 153, 'TEST WB completion 20261022 A · 非正式批准', 1458, 999)


class SuiteTests(unittest.TestCase):
    def test_full_dispatch_with_synthetic_child_results_only(self):
        self.full_fake(False)

    def test_preexisting_workbench_records_and_zero_output_child_cannot_green(self):
        self.full_fake(True)

    def full_fake(self, stale):
        from playwright_suite import Ledger, LEGACY, ROUTES, HISTORY
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); out=base/'fresh'; out.mkdir()
            state=base/'state'; state.write_text('{"browserPassword":"unit"}')
            fixture=base/'fixture'
            data=config()
            data['tenant_name']='芋道源码'
            data['accounts'].update({r:{'username':'hrmpw_'+r,'password_env':'HRM_PW_'+r.upper()}
                                     for r in ('publisher','exporter')})
            data['cases']['release']=dict(project_id=99,project_key='TEST_PW_REL',project_name='TEST PW rel',
                exporter_user_id=9,exporter_grant_id=10,confirm_revoke_grant=10,
                exporter_grant_evidence='TEST_PW_DISPOSABLE:UNIT')
            fixture.write_text(json.dumps(data)); fixture.chmod(0o600)
            l=Ledger(out,True)
            examples={
                'confirmation':dict(status='CONFIRMED',missingMappingBlocked=True,wrongReviewerBlocked=True),
                'context':dict(untrustedReturnTargetIgnored=True,cases=[dict(module=m,returnSucceeded=True)
                        for m in ('OV','PLAN','CALC','TAX','ATT','OT','HOUR','INS','RPT')]),
                'mobile':{'cases':[dict(viewportWidth=w,hasTouch=True,persistedAfterRefresh=True,pageErrors=[])
                                   for w in (390,768,1440)]},
                'payroll':dict(realLogin=True,archivedBatchVisible=True,ownerActualSalaryVisible='synthetic'),
                'tax':dict(status='已对账',difference=0,paid=18,expectedTax=18),
                'versions':dict(versions=[dict(version=n,employeeNameVisible=True) for n in (1,2)]),
                'attendance':dict(status='已关闭',ownerVisible=True,reviewerVisible=True,historyActions=HISTORY)}
            def simulate(argv,**unused):
                script=Path(argv[1]).name
                output=b''
                if script=='browser_acceptance.py':
                    lines=['Passed: real browser login']+['Passed: /hrm-payroll/'+r for r in ROUTES]
                    lines.append(json.dumps(dict(browserRoutes=19,uncaughtErrors=0,hrmApiErrors=0)))
                    output='\n'.join(lines).encode()
                else:
                    case=argv[argv.index('--case')+1]
                    if script=='runtime_browser_workflows.py':
                        where=Path(argv[argv.index('--output-dir')+1]); where.mkdir(exist_ok=True)
                        fname=next(filename for kind,_,filename in LEGACY if kind==case)
                        (where/fname).write_text(json.dumps(examples[case]))
                    else:
                        if stale:
                            return SimpleNamespace(returncode=0,stdout=b'')
                        target=Path(argv[argv.index('--evidence-parent')+1])/('hrm-pw-'+case+'-unit')
                        target.mkdir(mode=0o700)
                        e=dict(flow='review',requirement_id=23,versions=[1,2,3,4],states=['CONFIRMED','DISPUTED','REVIEWING','CONFIRMED'],invalid_edit_did_not_persist=True,old_signature_preserved_in_history=True) if case=='review' else dict(positive_state='READY',negative_state='DENIED',release_id=11,job_id=9,denial_code=403,revoked_grant_id=10,workbook={'sha256':'a'*64,'data_rows_per_sheet':{str(n):1 for n in range(6)}})
                        (target/'result.json').write_text(json.dumps(dict(case=case,status='PASS',passed=True,evidence=e)))
                return SimpleNamespace(returncode=0,stdout=output)
            with patch('playwright_suite.subprocess.run',side_effect=simulate):
                l.run_smoke(state,{})
                l.run_legacy({v:state for _,v,_ in LEGACY},{v:out/v for _,v,_ in LEGACY},{})
                if stale:
                    for case in ('review','release'):
                        target=out/('hrm-pw-'+case+'-old'); target.mkdir(mode=0o700)
                        evidence=(dict(flow='review',requirement_id=23,versions=[1,2,3,4],
                            states=['CONFIRMED','DISPUTED','REVIEWING','CONFIRMED'],
                            invalid_edit_did_not_persist=True,old_signature_preserved_in_history=True)
                            if case=='review' else dict(positive_state='READY',negative_state='DENIED',
                            release_id=11,job_id=9,denial_code=403,revoked_grant_id=10,
                            workbook={'sha256':'a'*64,'data_rows_per_sheet':{str(n):1 for n in range(6)}}))
                        (target/'result.json').write_text(json.dumps(dict(case=case,status='PASS',passed=True,evidence=evidence)))
                    with self.assertRaises(RuntimeError):
                        l.run_workbench(fixture,0,{})
                    with self.assertRaises(RuntimeError):
                        l.finish()
                    result=json.loads((out/'browser-suite.json').read_text())
                    self.assertEqual(result['status'],'INCOMPLETE')
                    self.assertEqual(len(result['checks']),29)
                    self.assertEqual(result['invocationsStarted'],10)
                    self.assertEqual(l.rows['workbench/review']['status'],'FAILED')
                    self.assertEqual(l.rows['workbench/release']['status'],'NOT_RUN')
                    self.assertEqual(result['invocations'][-1]['exitCode'],0)
                    return
                l.run_workbench(fixture,0,{})
                l.finish()
            result=json.loads((out/'browser-suite.json').read_text())
            self.assertEqual(result['status'],'PASS')
            self.assertEqual(len(result['invocations']),11)
            self.assertEqual(len(result['checks']),29)
            self.assertFalse(list(out.rglob('*fixture*.json')))
            self.assertFalse(any('hrmpw_' in f.read_text() for f in out.rglob('*.json')))


    def test_prd_preflight_blocks_before_any_workbench_side_effect(self):
        from playwright_suite import Ledger
        from smoke_prd_project import preflight_project
        fixture=json.loads((Path(__file__).resolve().parents[2]/'docs/hrm-workbench-playwright-regression.md').read_text().split('```json',1)[1].split('```',1)[0])
        for missing in ('shape','secret'):
            with tempfile.TemporaryDirectory() as t:
                base=Path(t); out=base/'results';out.mkdir(); state=base/'private';state.mkdir(mode=0o700)
                if missing=='secret':
                    fixture['accounts']['prd']=dict(username='hrmpw_prd',password_env='HRM_PW_PRD')
                    fixture['cases']['smoke_prd']=dict(project_id=701,confirm_empty_project_id=701,
                        project_name='TEST PW PRD offline',project_key='TEST_PW_PRD_OFFLINE')
                staged=base/'fixture';staged.write_text(json.dumps(fixture));staged.chmod(0o600)
                ledger=Ledger(out,True)
                with patch.object(ledger,'command') as child,self.assertRaises(RuntimeError):
                    ledger.run_workbench(staged,0,{},state,preflight_project)
                self.assertFalse(child.called)
                self.assertEqual(ledger.calls,0)
                self.assertTrue(all(ledger.rows['workbench/'+c]['reason']=='project_prd_fixture_preflight' for c in ('review','release')))
                self.assertTrue((state/'workbench-fixture.private.json').is_file())
                self.assertFalse(list(out.rglob('*fixture*.json')))

    def test_workbench_parent_identity_and_no_symlink(self):
        from playwright_suite import workbench_output
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); parent=base/'call'; parent.mkdir(mode=0o700)
            st=parent.stat(); identity=(st.st_dev,st.st_ino)
            other=base/'elsewhere'; other.mkdir(mode=0o700); (other/'result.json').write_text('{}')
            child=parent/'hrm-pw-review-old'
            child.symlink_to(other,target_is_directory=True)
            with self.assertRaises(ValueError):
                workbench_output(parent,identity,'review')
            child.unlink(); child.mkdir(mode=0o700); result=child/'result.json'; result.symlink_to(other/'result.json')
            with self.assertRaises(ValueError):
                workbench_output(parent,identity,'review')
            result.unlink()
            import os
            os.link(other/'result.json',result)
            with self.assertRaises(ValueError):
                workbench_output(parent,identity,'review')
            parent.rename(base/'original');parent.mkdir(mode=0o700)
            with self.assertRaises(ValueError):
                workbench_output(parent,identity,'review')

    def test_mysql_identity_binding_fail_closed(self):
        from runtime_mysql_identity import verify, child_container
        cid='a'*64; uuid='12345678-1234-1234-1234-123456789abc'
        self.assertEqual(child_container({}), 'codex-ruoyi-mysql')
        self.assertEqual(child_container({'HRM_GATE_ACTIVE':'1','HRM_GATE_VERIFIED_MYSQL_ID':cid}),cid)
        for env in ({'HRM_GATE_ACTIVE':'1'},{'HRM_GATE_VERIFIED_MYSQL_ID':'alias'}):
            with self.assertRaises(ValueError): child_container(env)
        ok=[ 'test', 'unix:///var/run/docker.sock', cid+'|/codex-ruoyi-mysql|true|'+json.dumps([dict(HostIp='127.0.0.1',HostPort='13306')]),uuid,uuid]
        for index, bad in [
                (None,None),(1,'ssh://remote'),(2,ok[2].replace('13306','3306')),
                (2,ok[2].replace('127.0.0.1','0.0.0.0')),(2,ok[2].replace(cid,'b'*64)),
                (2,ok[2].replace('|true|','|false|')),(3,'invalid'),(4,uuid.replace('8','9'))]:
            calls=[]; replies=ok.copy()
            if index is not None:
                replies[index]=bad
            def run(cmd):
                calls.append(cmd); return replies[len(calls)-1]
            with self.subTest(index=index,bad=bad):
                if index is None:
                    self.assertEqual(verify(cid,13306,invoke=run,environ={}),cid)
                else:
                    with self.assertRaises(ValueError): verify(cid,13306,invoke=run,environ={})
                self.assertTrue(all(all(q not in str(c) for q in ('UPDATE','CREATE DATABASE','INSERT'))
                                    for c in calls))
            if index==2:
                self.assertEqual(len(calls),3)
        for env,identifier in [({'DOCKER_HOST':'tcp://remote'},cid),({},''),({},'short')]:
            with self.assertRaises(ValueError):
                verify(identifier,13306,invoke=lambda _: self.fail('unexpected read'),environ=env)

    def test_ledger_integrity_and_complete_inventory(self):
        from playwright_suite import Ledger, ids
        with tempfile.TemporaryDirectory() as t:
            base=Path(t)
            l=Ledger(base,True)
            checks=ids(True)
            self.assertEqual(len(set(checks)),29)
            self.assertEqual(sum(c.startswith('legacy/payroll/') for c in checks),2)
            self.assertIn('legacy/attendance/attendance',checks)
            with self.assertRaises(RuntimeError):
                l.finish()
            with self.assertRaises(ValueError):
                l.set(checks[0],'PASS','no evidence')
            f=base/'synthetic'
            f.write_text('unit data')
            l.calls=11
            l.invocations=[{'checks':checks[:19],'exitCode':0}]+[{'checks':[c],'exitCode':0} for c in checks[19:]]
            for i in checks:
                l.set(i,'PASS','synthetic_unit_only',f)
            l.finish()
            self.assertEqual(json.loads((base/'browser-suite.json').read_text())['status'],'PASS')
            with self.assertRaises(ValueError):
                l.set(checks[0],'PASS','duplicate',f)
            f.write_text('changed')
            with self.assertRaises(RuntimeError):
                l.finish()
            f.unlink()
            with self.assertRaises(RuntimeError):
                l.finish()

    def test_failed_and_stale_legacy_evidence(self):
        from playwright_suite import Ledger, LEGACY
        for stale,rc in [(True,0),(False,1),(False,0)]:
            with tempfile.TemporaryDirectory() as t:
                base=Path(t); l=Ledger(base,False)
                artifact=base/LEGACY[0][2]
                if stale:
                    artifact.write_text('{}')
                def fake(*args):
                    artifact.write_text('{"wrong_case":true}')
                    return rc,''
                with patch.object(l,'command',side_effect=fake) as invoke, self.assertRaises(RuntimeError):
                    l.run_legacy({'base':base/'synthetic'},{'base':base},{})
                self.assertEqual(invoke.call_count,0 if stale else 1)
                self.assertEqual(l.rows['legacy/confirmation/base']['status'],'BLOCKED' if stale else 'FAILED')
                self.assertEqual(l.rows['legacy/context/base']['status'],'NOT_RUN')

    def test_partial_smoke_bounded_missing_fixture_and_attendance(self):
        from playwright_suite import Ledger, HISTORY, legacy_evidence
        with tempfile.TemporaryDirectory() as t:
            base=Path(t); l=Ledger(base,True); state=base/'state'
            state.write_text('{"browserPassword":"offline-fixture"}')
            with patch.object(l,'command',return_value=(1,'Passed: real browser login\nPassed: /hrm-payroll/overview\n')),self.assertRaises(RuntimeError):
                l.run_smoke(state,{})
            self.assertEqual(l.rows['route/overview']['status'],'PASS')
            self.assertEqual(l.rows['route/requirement']['status'],'BLOCKED')
            self.assertEqual(l.rows['route/formula']['status'],'NOT_RUN')
            with self.assertRaises(RuntimeError):
                l.run_workbench(base/'absent',0,{})
            self.assertTrue(all(l.rows['workbench/'+c]['status']=='BLOCKED' for c in ('review','release')))
            data=dict(status='已关闭',ownerVisible=True,reviewerVisible=True,historyActions=HISTORY,pageErrors=[])
            self.assertTrue(legacy_evidence('attendance',data))
            for change in [dict(status='open'),dict(reviewerVisible=False),dict(historyActions=HISTORY[:-1]),dict(ownerVisible=False)]:
                self.assertFalse(legacy_evidence('attendance',{**data,**change}))


if __name__ == '__main__':
    unittest.main()
