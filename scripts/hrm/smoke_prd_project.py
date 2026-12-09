"""Project-bound synthetic PRD initialization. No grants, SQL or legacy write fallback."""
import io
import json
from pathlib import Path
import re
import stat

EXPECTED = {f'{prefix}-{i:02d}' for prefix,n in (
    ('OV',4),('PLAN',4),('CALC',5),('TAX',5),('ATT',5),('OT',5),('HOUR',5),
    ('INS',5),('RPT',5),('COL',3)) for i in range(1,n+1)}
REQ = '/hrm/payroll/requirement'


def need(condition, message):
    if not condition:
        raise ValueError(message)


def load_project(path, base, tenant):
    path=Path(path)
    repo=Path(__file__).resolve().parents[2]
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and not st.st_mode & 0o077 and repo not in path.resolve().parents,
         'need private outside-checkout TEST fixture')
    cfg=json.loads(path.read_text())
    need(cfg['isolated_test_environment'] is True and cfg['api_url']==base=='http://127.0.0.1:48080/admin-api'
         and str(cfg['tenant_id'])==tenant=='1', 'fixture must match the owned local TEST service and tenant')
    f=cfg['cases']['smoke_prd']
    pid=f['project_id']
    need(type(pid) is int and pid>0 and re.fullmatch(r'TEST_PW_PRD_[A-Z0-9_]+',f['project_key'])
         and f['project_name'].startswith('TEST PW PRD ') and f['project_name'][12:].strip()
         and f['confirm_empty_project_id']==pid and type(f['confirm_empty_project_id']) is int,
         'need explicitly designated empty TEST PRD project')
    need(all(x.get('project_id')!=pid for k,x in cfg['cases'].items() if k!='smoke_prd'),
         'PRD fixture must not share a business workflow project')
    account=cfg['accounts']['prd']
    need(re.fullmatch('hrmpw[a-z0-9_]+',account['username']) and re.fullmatch('HRM_PW_[A-Z0-9_]+',account['password_env']),
         'TEST account required')
    need(all(a['username']!=account['username'] for k,a in cfg['accounts'].items() if k!='prd'),
         'distinct TEST PRD account required')
    return f,account


def preflight_project(path, env):
    fixture,account=load_project(path,'http://127.0.0.1:48080/admin-api','1')
    need(bool(env.get(account['password_env'])), 'missing TEST PRD secret environment variable')
    return fixture


def identity(rows,pid):
    need(isinstance(rows,list) and len(rows)==46, 'expected exactly 46 project candidates')
    out={}
    for row in rows:
        code=row['code']
        need(row['projectId']==pid and type(row['id']) is int and row['id']>0
             and row['scopeDecision']=='CANDIDATE' and row['templateItemId']==code
             and code in EXPECTED and code not in out, 'candidate identity mismatch')
        out[code]=row['id']
    need(set(out)==EXPECTED and len(set(out.values()))==46, 'wrong 46 candidate identities')
    return out


def run_project(f,result,call):
    pid=f['project_id']
    project=[x for x in result('/hrm/payroll/requirement-project/list') if x.get('id')==pid
             and x.get('projectKey')==f['project_key'] and x.get('name')==f['project_name']]
    need(len(project)==1,'fresh authorized TEST PRD project not visible')
    scope='?projectId='+str(pid)
    rows=lambda: result(REQ+'/list'+scope)
    need(rows()==[], 'designated TEST PRD project must be empty before initialization')
    added=result(REQ+'/initialize'+scope,{},'POST')
    need(type(added) is int and added==46, 'wrong initial project template count')
    first=identity(rows(),pid)
    again=result(REQ+'/initialize'+scope,{},'POST')
    need(type(again) is int and again==0 and identity(rows(),pid)==first,'project initialization not idempotent')
    from openpyxl import load_workbook
    book=load_workbook(io.BytesIO(call(REQ+'/export'+scope)),read_only=True,data_only=True)
    try:
        need(book.sheetnames==['评审清单'],'expected full TEST project export')
        values=iter(book.active.values)
        head=next(values)
        pc,cc=head.index('项目编号'),head.index('需求编号')
        exported=[(str(r[pc]),r[cc]) for r in values]
        need(len(exported)==46 and set(exported)=={(str(pid),code) for code in EXPECTED},'export does not match project candidates')
    finally:
        book.close()
    return {'passed':True,'projectId':pid,'candidateCount':len(first),'repeatAdded':again,
            'stableRowIds':True,'projectBoundWorkbookRows':len(exported)}

def verify_result(path, pid):
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,'fresh PRD result required')
    record=json.loads(path.read_text())
    expected={'passed':True,'projectId':pid,'candidateCount':46,'repeatAdded':0,'stableRowIds':True,'projectBoundWorkbookRows':46}
    # Strict integer vs boolean comparisons, as JSON true == Python 1.
    need(isinstance(record,dict) and record.keys()==expected.keys()
         and all(type(record[k]) is type(v) and record[k]==v for k,v in expected.items()),
         'incomplete PRD result')
