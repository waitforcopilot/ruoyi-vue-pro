"""Evidence aggregation for the gate's own fresh, still-running synthetic stack."""
import hashlib
import json
import re
from pathlib import Path
import stat
import tempfile
import subprocess
import sys
import time

ROUTES = ('overview','requirement','formula','grade','salary-proposal','batch','payment','tax-policy',
          'attendance','work','insurance-policy','insurance-bill','input','input-issue','cost','analysis',
          'entity','wage-recovery','insurance-adjustment')
# kind, fixture variant, evidence emitted by the legacy script
LEGACY = (
    ('confirmation','base','f04-browser.json'), ('context','base','f06-browser.json'),
    ('mobile','base','f07-browser.json'), ('payroll','base','f08-browser.json'),
    ('payroll','personnel','f08-browser.json'), ('tax','tax','tax-filing-browser.json'),
    ('versions','bonus','salary-version-browser.json'), ('attendance','attendance','attendance-browser.json'))
KINDS = tuple(dict.fromkeys(case for case,_,_ in LEGACY))
WB = ('review','release')
HISTORY = ['CREATE','SUBMIT','REJECT','SUBMIT','APPROVE','CLOSE','REOPEN','SUBMIT','APPROVE','CLOSE']


def workbench_output(parent, before, case):
    # The parent was exclusively created immediately before launch. Never consult
    # another invocation's result or follow an intermediate symlink.
    now=parent.lstat()
    if (not stat.S_ISDIR(now.st_mode) or (now.st_dev,now.st_ino)!=before
            or now.st_mode & 0o077):
        raise ValueError('invocation evidence root changed')
    children=list(parent.iterdir())
    if len(children)!=1:
        raise ValueError('missing or ambiguous invocation directory')
    child=children[0]
    if (not child.name.startswith(f'hrm-pw-{case}-') or not stat.S_ISDIR(child.lstat().st_mode)
            or child.lstat().st_mode & 0o077):
        raise ValueError('unexpected invocation directory')
    result=child/'result.json'
    info=result.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
        raise ValueError('invalid invocation result')
    return result


def ids(full):
    return ([f'route/{r}' for r in ROUTES] if full else []) + [
        f'legacy/{kind}/{variant}' for kind,variant,_ in LEGACY] + (
        [f'workbench/{c}' for c in WB] if full else [])


def legacy_evidence(case, data):
    if not isinstance(data, dict) or data.get('pageErrors', []) != []:
        return False
    if case == 'confirmation':
        return data.get('status') == 'CONFIRMED' and data.get('missingMappingBlocked') is True and data.get('wrongReviewerBlocked') is True
    if case == 'context':
        return data.get('untrustedReturnTargetIgnored') is True and [c.get('module') for c in data['cases'] if c.get('returnSucceeded') is True] == ['OV','PLAN','CALC','TAX','ATT','OT','HOUR','INS','RPT']
    if case == 'mobile':
        return [c.get('viewportWidth') for c in data['cases'] if c.get('hasTouch') is True and c.get('persistedAfterRefresh') is True and c.get('pageErrors')==[]] == [390,768,1440]
    if case == 'payroll':
        return data.get('realLogin') is True and data.get('archivedBatchVisible') is True and bool(data.get('ownerActualSalaryVisible'))
    if case == 'tax':
        return data.get('status') == '已对账' and data.get('difference') == 0 and data.get('paid') == data.get('expectedTax') == 18
    if case == 'versions':
        return len(data['versions']) == 2 and len({v['version'] for v in data['versions'] if v.get('employeeNameVisible') is True}) == 2
    if case == 'attendance':
        return data.get('status') == '已关闭' and data.get('ownerVisible') is True and data.get('reviewerVisible') is True and data.get('historyActions') == HISTORY
    return False


class Ledger:
    def __init__(self, output, full):
        self.full = full
        self.output = output
        self.rows = {i:{'id':i,'status':'NOT_RUN'} for i in ids(full)}
        self.phase = 'stack_preflight'
        self.calls = 0
        self.invocations = []
        self.save()

    def save(self):
        rows=list(self.rows.values())
        green = (self.phase == 'complete' and list(self.rows)==ids(self.full)
                 and self.calls == (11 if self.full else 8) and all(r['status']=='PASS' for r in rows))
        if green:
            covered=[c for entry in self.invocations for c in entry['checks']]
            green=(len(self.invocations)==self.calls and covered==ids(self.full)
                   and all(e['exitCode']==0 for e in self.invocations))
        if green:
            for row in rows:
                path=self.output/row['evidence']
                if (not path.is_file() or path.is_symlink() or self.output.resolve() not in path.resolve().parents
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']):
                    green=False
                    break
        path = self.output / 'browser-suite.json'
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'mode':'full' if self.full else 'legacy','status':'PASS' if green else ('BLOCKED' if self.phase in ('stack_preflight','mysql_identity','test_fixture_wait') else 'INCOMPLETE'),
            'phase':self.phase,'invocationsStarted':self.calls,'expectedInvocations':11 if self.full else 8,
            'invocations': self.invocations, 'checks':rows}, indent=2))
        tmp.replace(path)
        return green

    def set(self, i, status, why, evidence=None):
        if self.rows[i]['status'] != 'NOT_RUN' or status not in {'PASS','BLOCKED','FAILED'}:
            raise ValueError('duplicate or invalid check')
        row={'id':i,'status':status,'reason':why}
        if status == 'PASS' and evidence is None:
            raise ValueError('missing evidence')
        if evidence is not None:
            if evidence.is_symlink() or self.output.resolve() not in evidence.resolve().parents:
                raise ValueError('evidence must belong to current run')
            rel=evidence.relative_to(self.output)
            row.update(evidence=str(rel), sha256=hashlib.sha256(evidence.read_bytes()).hexdigest())
        self.rows[i]=row
        self.save()

    def command(self, script, args, env, checks):
        self.calls+=1
        invocation={'id':self.calls,'script':script,'checks':checks,'exitCode':None}
        self.invocations.append(invocation)
        self.save()
        # Never include stdout/stderr, credentials or private record contents in totals.
        cp=subprocess.run([sys.executable,str(Path(__file__).with_name(script)),*map(str,args)],
                          env=env, stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        invocation['exitCode']=cp.returncode
        self.save()
        return cp.returncode, cp.stdout.decode('utf-8',errors='replace')

    def run_legacy(self, states, dirs, env):
        self.phase='legacy_browser'
        for case,variant,file in LEGACY:
            key=f'legacy/{case}/{variant}'
            path=dirs[variant]/file
            if path.exists() or path.is_symlink():
                self.set(key,'BLOCKED','preexisting_artifact')
                raise RuntimeError('Preexisting browser evidence')
            rc,_=self.command('runtime_browser_workflows.py',
                ['--case',case,'--state-file',states[variant],'--output-dir',dirs[variant]],env,[key])
            try:
                ok=rc==0 and path.is_file() and not path.is_symlink() and legacy_evidence(case,json.loads(path.read_text()))
            except (OSError,TypeError,KeyError,ValueError,AttributeError):
                ok=False
            self.set(key,'PASS' if ok else 'FAILED','exit_and_evidence' if ok else 'runner_or_evidence',path if ok else None)
            if not ok:
                raise RuntimeError('Legacy browser check did not pass')

    def run_smoke(self, state, env):
        self.phase='route_smoke'
        args=['--username','hrmacceptoperator','--password-env','HRM_GATE_ROUTE_SECRET']
        if env.get('HRM_CHROMIUM_PATH'):
            args+=['--chromium-executable',env['HRM_CHROMIUM_PATH']]
        rc,stdout=self.command('browser_acceptance.py',args,
            dict(env, HRM_GATE_ROUTE_SECRET=json.loads(state.read_text())['browserPassword']), ['route/'+r for r in ROUTES])
        lines=stdout.splitlines()
        expected=['Passed: real browser login',*['Passed: /hrm-payroll/'+route for route in ROUTES]]
        try:
            complete=rc==0 and lines[:-1]==expected and json.loads(lines[-1])=={'browserRoutes':19,'uncaughtErrors':0,'hrmApiErrors':0}
        except (ValueError,IndexError):
            complete=False
        if not complete:
            # Only attribute successful route markers in actual execution order. The
            # first missing route is not a proven product bug (it may be a driver error).
            evidence=self.output/'route-smoke-partial.json'
            prefix=[]
            if lines[:1]==expected[:1]:
                for index,route in enumerate(ROUTES,1):
                    if lines[index:index+1]!=expected[index:index+1]:
                        break
                    prefix.append(route)
            if len(prefix)==len(ROUTES):
                prefix=prefix[:-1]  # last route cannot certify a broken terminal summary
            evidence.write_text(json.dumps({'exitCode':rc,'completedPrefix':prefix}))
            for route in prefix:
                self.set('route/'+route,'PASS','fresh_route_marker',evidence)
            self.set('route/'+ROUTES[len(prefix)],'BLOCKED','smoke_batch_incomplete')
            raise RuntimeError('Incomplete route smoke evidence; remaining routes not certified')
        path=self.output/'route-smoke.json'
        path.write_text(json.dumps({'routes':list(ROUTES),'exitCode':rc,'uncaughtErrors':0,'hrmApiErrors':0}))
        for route in ROUTES:
            self.set('route/'+route,'PASS','fresh_route_marker_and_clean_summary',path)

    def run_workbench(self, fixture, wait_seconds, env, private_dir=None, preflight=None):
        # Standalone tests/callers do not retain a private copy after this call.
        # The actual gate supplies its own private session directory so the
        # subsequent PRD subprocess consumes precisely this same staged config.
        if private_dir is None:
            with tempfile.TemporaryDirectory(prefix='hrm-pw-private-') as d:
                return self._run_workbench(fixture, wait_seconds, env, Path(d),preflight)
        return self._run_workbench(fixture, wait_seconds, env, private_dir,preflight)

    def _run_workbench(self, fixture, wait_seconds, env, private_dir,preflight):
        from playwright_workbench import load_fixture
        self.phase='test_fixture_wait'
        self.save()
        print('Ready for NEW dedicated workbench fixtures on running disposable stack; atomically place the private fixture file.',flush=True)
        until=time.monotonic()+wait_seconds
        while not fixture.exists() and time.monotonic()<until:
            time.sleep(min(1,max(0,until-time.monotonic())))
        try:
            if not fixture.is_file() or fixture.is_symlink():
                raise ValueError()
            # Snapshot the private manifest atomically staged by the operator. Both
            # processes consume exactly the bytes we preflight, not a later replacement.
            if fixture.stat().st_mode & 0o077:
                raise ValueError()
            private_dir=Path(private_dir)
            from playwright_workbench import outside_checkout
            ps=private_dir.lstat()
            base=outside_checkout(private_dir)
            if (not stat.S_ISDIR(ps.st_mode) or ps.st_mode & 0o077 or base==self.output.resolve()
                    or self.output.resolve() in base.parents):
                raise ValueError()
            target=base/'workbench-fixture.private.json'
            with target.open('xb') as f:
                target.chmod(0o600)
                f.write(fixture.read_bytes())
            fixture=target
            for case in WB:
                cfg=load_fixture(fixture,case)
                if cfg['frontend_url']!='http://127.0.0.1:4173' or cfg['api_url']!='http://127.0.0.1:48080/admin-api' or cfg['tenant_id']!=1 or cfg['tenant_name']!='芋道源码':
                    raise ValueError()
            if cfg['cases']['review']['project_id']==cfg['cases']['release']['project_id']:
                raise ValueError()
        except (ValueError,OSError,KeyError,TypeError,AttributeError):
            for case in WB:
                self.set('workbench/'+case,'BLOCKED','fresh_role_fixtures_required')
            raise RuntimeError('No valid fresh workbench fixtures for owned stack') from None
        if preflight is not None:
            try:
                preflight(fixture,env)
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                for case in WB:
                    self.set('workbench/'+case,'BLOCKED','project_prd_fixture_preflight')
                raise RuntimeError('BLOCKED: TEST PRD fixture/credentials missing; workbench cases not started') from None
        self.phase='workbench_browser'
        for case in WB:
            key='workbench/'+case
            run_parent=Path(tempfile.mkdtemp(prefix='workbench-call-'+case+'-',dir=self.output))
            info=run_parent.lstat()
            before=(info.st_dev,info.st_ino)
            if any(run_parent.iterdir()):
                self.set(key,'BLOCKED','invocation_root_not_empty')
                raise RuntimeError('Invocation evidence directory unexpectedly occupied')
            args=['--case',case,'--fixture',fixture,'--evidence-parent',run_parent]
            if env.get('HRM_CHROMIUM_PATH'):
                args+=['--chromium-executable',env['HRM_CHROMIUM_PATH']]
            rc,_=self.command('playwright_workbench.py',args,env,[key])
            try:
                path=workbench_output(run_parent,before,case)
                data=json.loads(path.read_text())
                e=data.get('evidence') or {}
                if case=='review':
                    versions=e.get('versions',[])
                    correct=(e.get('flow')=='review' and e.get('requirement_id')==cfg['cases']['review']['review']['requirement_id']
                             and e.get('states')==['CONFIRMED','DISPUTED','REVIEWING','CONFIRMED']
                             and len(versions)==4 and all(type(v) is int for v in versions)
                             and versions==list(range(versions[0],versions[0]+4))
                             and e.get('invalid_edit_did_not_persist') is True and e.get('old_signature_preserved_in_history') is True)
                else:
                    book=e.get('workbook') or {}
                    sizes=book.get('data_rows_per_sheet') or {}
                    correct=(e.get('positive_state')=='READY' and e.get('negative_state')=='DENIED'
                             and e.get('denial_code') in (403,1050810043)
                             and all(type(e.get(k)) is int and e[k]>0 for k in ('release_id','job_id'))
                             and e.get('revoked_grant_id')==cfg['cases']['release']['exporter_grant_id']
                             and bool(re.fullmatch('[a-f0-9]{64}',book.get('sha256','')))
                             and len(sizes)==6 and all(type(n) is int and n>=0 for n in sizes.values()))
                ok=rc==0 and data.get('case')==case and data.get('status')=='PASS' and data.get('passed') is True and correct
                blocked=rc!=0 and data.get('case')==case and data.get('status')=='BLOCKED'
            except (OSError,ValueError,AttributeError,TypeError):
                ok=blocked=False
            self.set(key,'PASS' if ok else ('BLOCKED' if blocked else 'FAILED'),
                     'verified_workflow_result' if ok else 'runner_or_evidence',path if ok else None)
            if not ok:
                raise RuntimeError('Workbench browser check did not pass')

    def finish(self):
        self.phase='complete'
        if not self.save():
            raise RuntimeError('Suite incomplete')
