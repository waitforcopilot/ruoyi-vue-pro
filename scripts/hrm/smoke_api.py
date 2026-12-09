#!/usr/bin/env python3
"""Exercise committed payroll APIs against an isolated local test environment."""
import argparse
from pathlib import Path
from smoke_prd_project import load_project, run_project
import json
import os
import urllib.request
import urllib.parse
import urllib.error

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:48080/admin-api")
parser.add_argument("--tenant-id", default="1")
parser.add_argument("--username", default="admin")
parser.add_argument("--password-env", default="HRM_SMOKE_PASSWORD")
mode=parser.add_mutually_exclusive_group()
mode.add_argument("--initialize", action="store_true", help="Verify PRD initialization/export on a dedicated empty TEST project only")
mode.add_argument("--catalog-only", action="store_true", help="Check salary catalog plus read-only API checks; does not certify project-bound PRD initialization/export")
parser.add_argument("--project-fixture", type=Path)
parser.add_argument("--project-result", type=Path)
args = parser.parse_args()
if urllib.parse.urlparse(args.base_url).hostname not in ("127.0.0.1", "localhost"):
    parser.error("This smoke test only supports a local test environment")
if args.initialize:
    if args.project_fixture is None:
        parser.error('PRD initialization requires --project-fixture; global writes are never attempted')
    try:
        fixture,account=load_project(args.project_fixture,args.base_url,args.tenant_id)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        parser.error('BLOCKED: dedicated empty TEST PRD project and role required')
    args.username,args.password_env=account['username'],account['password_env']
elif args.project_fixture or args.project_result:
    parser.error('project options require --initialize')
password = os.environ.get(args.password_env)
if not password:
    parser.error(f"Set {args.password_env} for the test account")
headers = {"tenant-id": args.tenant_id, "Content-Type": "application/json"}

class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        # Never forward a TEST browser/service credential through a redirect.
        return None


opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly())


def call(path, data=None, method=None, authenticated=True):
    selected = headers if authenticated else {"tenant-id": args.tenant_id}
    request = urllib.request.Request(
        args.base_url.rstrip("/") + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers=selected,
        method=method,
    )
    try:
        with opener.open(request, timeout=30) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        return error.read()

def result(path, data=None, method=None):
    response = json.loads(call(path, data, method))
    if response.get("code") != 0:
        raise RuntimeError(f"{path}: result code {response.get('code')}")
    return response.get("data")

headers["Authorization"] = "Bearer test1"
assert json.loads(call("/hrm/payroll/requirement/list")).get("code") == 401, "Mock authentication must be disabled"
headers.pop("Authorization")
login = result("/system/auth/login", {"username": args.username, "password": password})
headers["Authorization"] = "Bearer " + login["accessToken"]
result("/system/auth/get-permission-info")
if args.initialize:
    # Technical account login alone never confers project EDIT/EXPORT; use real authorization.
    facts=run_project(fixture,result,call)
    if args.project_result:
        with args.project_result.open('x') as dest:
            json.dump(facts,dest)
    print('Passed: 46 project-bound candidates, stable identities on repeat and matching TEST workbook')
    raise SystemExit(0)
for path in (
    "/hrm/payroll/requirement/list",
    "/hrm/payroll/batch/page?pageNo=1&pageSize=10",
    "/hrm/payroll/payment/batches?pageNo=1&pageSize=10",
    "/hrm/payroll/payment/templates",
    "/hrm/payroll/formula/list",
    "/hrm/payroll/formula/groups",
    "/hrm/payroll/formula/variables",
    "/hrm/payroll/grade-policy/list",
    "/hrm/payroll/grade-policy/variables",
    "/hrm/payroll/salary-proposal/list",
    "/hrm/payroll/salary-proposal/employees",
    "/hrm/payroll/entity/list",
    "/hrm/payroll/cost/options",
    "/hrm/payroll/financial/options",
    "/hrm/payroll/input-issue/selectors",
    "/hrm/payroll/tax-policy/entities",
    "/hrm/payroll/overview/entities",
    "/hrm/payroll/wage-recovery/entities",
    "/hrm/payroll/insurance-adjustment/entities",
):
    result(path)
    print(f"Passed: {path.split('?')[0]}")
if args.catalog_only:
    result("/hrm/salary/option/sync", {}, "PUT")
    first_catalog = result("/hrm/salary/option/list")
    result("/hrm/salary/option/sync", {}, "PUT")
    assert first_catalog == result("/hrm/salary/option/list"), "Catalog sync must be idempotent"
    from pathlib import Path
    import re
    enum_file = Path(__file__).resolve().parents[2] / "yudao-module-hrm/src/main/java/cn/iocoder/yudao/module/hrm/enums/salary/config/HrmSalaryOptionCodeEnum.java"
    required = {int(code) for code in re.findall(r'^    [A-Z_]+\((\d+),', enum_file.read_text(), re.M)}
    catalog = {row["code"]: row for row in first_catalog}
    missing = required - catalog.keys()
    assert not missing, f"Missing salary items {sorted(missing)}: apply complete-catalog migration and PUT /hrm/salary/option/sync"
    for code in required:
        item = catalog[code]
        assert item["enabled"] and item["parentCode"] == code // 1000, f"Invalid salary item {code}"
        assert catalog[item["parentCode"]]["enabled"], f"Disabled/missing category for {code}"
    print("Passed: complete, enabled and idempotent salary catalog")
if not args.catalog_only:
    assert call("/hrm/payroll/requirement/export")[:2] == b"PK"
else:
    print("NOT_RUN in catalog mode: project PRD initialization and scoped requirement workbook")
unauthenticated = json.loads(call("/hrm/payroll/requirement/list", authenticated=False))
assert unauthenticated.get("code") == 401
print("Passed: unauthenticated access rejection")

assert call("/hrm/payroll/grade-policy/import-template")[:2] == b"PK"
original_tenant = headers["tenant-id"]
try:
    headers["tenant-id"] = "2" if original_tenant != "2" else "1"
    assert json.loads(call("/hrm/payroll/requirement/list")).get("code") == 403
finally:
    headers["tenant-id"] = original_tenant
print("Passed: mock-token rejection, wrong-tenant rejection and grade Excel template")
