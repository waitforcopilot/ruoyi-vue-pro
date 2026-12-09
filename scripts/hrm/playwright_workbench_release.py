"""Synthetic local HRM release / workbook / old-job revocation regression (async Playwright).

A disposable seed is required; SUCCESS consumes one non-delegable export grant. No real
grant creation or authorization material is performed. This module is run via the shared
workbench harness. Never set a regular user's grant as the fixture.
"""
import asyncio
import hashlib
import re
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from openpyxl import load_workbook
from playwright.async_api import expect

SHEETS = ("评审版本说明", "功能需求清单", "数据源清单", "字段映射", "问题与待办", "范围与变更")
HEADERS = ("记录类型", "记录号", "所属记录", "字段名", "片段序号", "片段总数", "值类型", "内容")
MODE = "TEST合成验证，非正式业务批准"


def check(value, message):
    if not value:
        raise AssertionError(message)


def integer(value, label):
    check(type(value) is int and value > 0, label + " must be a positive integer")
    return value


def matches(resp, path, method, query=None):
    uri = urlparse(resp.url)
    if not uri.path.endswith(path) or resp.request.method != method:
        return False
    args = parse_qs(uri.query)
    return all(args.get(k) == [str(v)] for k, v in (query or {}).items())


async def value(resp):
    check(resp.ok, "expected successful HTTP response")
    envelope = await resp.json()
    check(isinstance(envelope, dict) and type(envelope.get("code")) is int
          and envelope["code"] == 0, "expected successful HRM response")
    return envelope.get("data")


async def action(page, button, path, method="POST", query=None):
    async with page.expect_response(lambda r: matches(r, path, method, query)) as hit:
        await button.click()
    return await hit.value


def verify_workbook(path, project_id, project_name, release_id, exporter_id):
    """Check content identity, not filename or MIME alone. Do not log cell contents."""
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        check(tuple(book.sheetnames) == SHEETS, "six expected worksheets missing or reordered")
        sizes, identity = {}, {}
        wanted = {("SUMMARY-1", "项目ID"): str(project_id),
                  ("SUMMARY-1", "项目当时名称"): project_name,
                  ("SUMMARY-1", "发布ID"): str(release_id),
                  ("SUMMARY-1", "合成或正式"): MODE,
                  ("EXPORT-METADATA", "本次导出人ID"): str(exporter_id)}
        for sheet in book:
            rows = iter(sheet.values)
            check(tuple(next(rows, ())) == HEADERS, f"unexpected header on {sheet.title}")
            n = 0
            for row in rows:
                n += 1
                check(len(row) == 8, f"unexpected row shape on {sheet.title}")
                if sheet.title == SHEETS[0] and row[0] == "DETAIL" and (row[2], row[3]) in wanted:
                    k = row[2], row[3]
                    check(k not in identity and str(row[4]) in ("1", "1.0")
                          and str(row[5]) in ("1", "1.0"), "ambiguous workbook identity")
                    identity[k] = str(row[7])
            sizes[sheet.title] = n
        check(identity == wanted, "workbook does not match TEST project, snapshot and exporting actor")
        return {"sha256": digest, "data_rows_per_sheet": sizes}
    finally:
        book.close()


def verify_grant(members, project_id, grant_id, user_id, marker):
    check(isinstance(members, list), "member inventory did not load")
    candidates = [m for m in members if m.get("effective") is True
                  and m.get("grant", {}).get("userId") == user_id]
    check(len(candidates) == 1, "export actor must have exactly one effective disposable grant")
    g = candidates[0]["grant"]
    check(g.get("projectId") == project_id and g.get("id") == grant_id
          and g.get("parentGrantId") and g.get("evidence") == marker, "grant identity mismatch")
    actions = {x.strip() for x in (g.get("actions") or "").split(",") if x.strip()}
    check(actions == {"READ", "EXPORT"} and not (g.get("delegableActions") or "").strip()
          and not any(m.get("effective") and m["grant"].get("parentGrantId") == grant_id
                      for m in members), "only a leaf, nondelegable READ+EXPORT test grant is permitted")
    return integer(g.get("grantVersion"), "grant version")


def exact_row(grid, number, column=0):
    # The marker is the cell itself; Element Plus often renders plain text, not a child element.
    target = grid.page.locator(f"td:nth-child({column + 1}) .cell").filter(
        has_text=re.compile(rf"^\s*{int(number)}\s*$"))
    return grid.locator("tr.el-table__row").filter(has=target)


async def run(h, fixture):
    pid = integer(fixture["project_id"], "project_id")
    gid = integer(fixture["exporter_grant_id"], "exporter_grant_id")
    uid = integer(fixture["exporter_user_id"], "exporter_user_id")
    marker = fixture["exporter_grant_evidence"]
    check(isinstance(marker, str) and re.fullmatch(r"TEST_PW_DISPOSABLE[A-Za-z0-9_.:-]{1,100}", marker),
          "exact disposable grant evidence marker is required")
    check(integer(fixture["confirm_revoke_grant"], "confirm_revoke_grant") == gid,
          "explicit disposable grant confirmation mismatch")
    name = fixture["project_name"]
    check(isinstance(name, str) and name.startswith("TEST"), "not a TEST project")
    publisher, exporter = await h.page("publisher"), await h.page("exporter")
    check(publisher.context is not exporter.context, "publisher/exporter require distinct sessions")
    base = h.base_url.rstrip("/")
    member_ep = "/hrm/payroll/requirement-project"
    gov = "/hrm/payroll/governance"
    query = {"projectId": pid}
    # Validate both identities and grant BEFORE publishing anything. h.assert_project also
    # validates the backend projectKey starts TEST_, which controls synthetic release mode.
    for page in (publisher, exporter):
        await h.assert_project(page, fixture)
    await publisher.goto(f"{base}/hrm-payroll/requirement?projectId={pid}&module=COL")
    member_button = publisher.get_by_role("button", name="项目成员与授权", exact=True)
    async def open_and_validate():
        m = await value(await action(publisher, member_button, member_ep+"/members", "GET", query))
        version = verify_grant(m, pid, gid, uid, marker)
        dlg = publisher.get_by_role("dialog", name="项目成员与授权")
        await expect(dlg).to_be_visible()
        return dlg, version
    dlg, initial_version = await open_and_validate()
    await dlg.get_by_role("button", name="关闭成员管理", exact=True).click()

    url = f"{base}/hrm-payroll/governance?projectId={pid}"
    # Keep membership UI in the original publisher page; no grant is altered until the
    # exporter has actually obtained a valid workbook bound to its own user and job.
    pub = await publisher.context.new_page()
    await pub.goto(url)
    button = lambda page, title: page.get_by_role("button", name=title, exact=True)
    gate = await value(await action(pub, button(pub, "执行发布预检查"), gov+"/precheck", "GET", query))
    check(gate.get("allowed") is True and not gate.get("blocks"), "TEST fixture not publish-ready")
    h.begin_assertions()  # TEST prerequisites independently checked; business assertions follow.
    token = "TEST-PW-"+uuid.uuid4().hex
    await pub.get_by_label("发布依据或草稿说明", exact=True).fill(token+": isolated test, not formal approval")
    await pub.get_by_label("幂等请求号", exact=True).fill(token)
    reply = await action(pub, button(pub, "发布本期完整需求基线"), gov+"/publish")
    payload = reply.request.post_data_json
    check(payload["projectId"] == pid and payload["draft"] is False and payload["requestKey"] == token,
          "unexpected publish request")
    rid = integer(await value(reply), "published snapshot id")
    table = lambda page: page.locator('[aria-label="发布快照表，可横向滚动"]')
    own_release = exact_row(table(pub), rid)
    await expect(own_release).to_contain_text(MODE)
    await expect(own_release).to_contain_text("需求基线")

    await exporter.goto(url)
    release = exact_row(table(exporter), rid)
    await expect(release).to_contain_text(MODE)
    reply = await action(exporter, button(release, "生成六表下载"), gov+"/export/create")
    check(reply.request.post_data_json.get("releaseId") == rid
          and reply.request.post_data_json.get("projectId") == pid, "unexpected export request")
    jid = integer(await value(reply), "export job id")
    job = exact_row(exporter.locator('section[aria-label="发布检查与固定快照"] .el-table').last, jid)
    await expect(job.locator("td").nth(1)).to_have_text(str(rid))
    deadline = time.monotonic()+60
    while not await button(job, "领取XLSX").count():
        check(time.monotonic() < deadline, "export did not reach READY in 60 seconds")
        state = (await job.locator("td").nth(2).inner_text()).strip()
        check(state in ("QUEUED", "GENERATING", "RUNNING", "READY", "PROCESSING"),
              "export failed before revocation")
        await button(job, "刷新下载任务").click()
        await asyncio.sleep(.25)
    await expect(job.locator("td").nth(2)).to_have_text("READY")
    ids = {"projectId": pid, "id": jid}
    async with exporter.expect_download() as out:
        success = await action(exporter, button(job, "领取XLSX"), gov+"/export/download", "GET", ids)
    check(success.ok and "spreadsheetml" in success.headers.get("content-type",""), "no successful XLSX")
    download = await out.value
    with tempfile.TemporaryDirectory(prefix="hrm-pw-test-") as tmp:
        path = Path(tmp) / "test.xlsx"
        await download.save_as(path)
        book = verify_workbook(path, pid, name, rid, uid)
    await download.delete()

    dlg, version = await open_and_validate()
    check(version == initial_version, "fixture grant changed since preflight")
    grant = exact_row(dlg, gid, column=1)  # first column is the expand chevron
    await button(grant, "撤销").click()
    await expect(dlg).to_contain_text(f"撤销授权 {gid}，预期版本 {version}")
    await dlg.locator(".el-form-item").filter(has_text="撤销理由").locator("textarea").fill(token)
    async with publisher.expect_response(lambda r: matches(r, member_ep+"/members", "GET", query)) as refresh:
        removed = await action(publisher, button(dlg, "确认撤销授权"), member_ep+"/member-revoke")
        check(removed.request.post_data_json.get("grantId") == gid
              and removed.request.post_data_json.get("projectId") == pid, "wrong grant targeted")
        await value(removed)
    after = await value(await refresh.value)
    check(any(m.get("effective") is False and m["grant"].get("id") == gid
              and m["grant"].get("revokeReason") == token for m in after), "revocation not persisted")
    await expect(grant).to_contain_text("已失效")

    # Normal UI on the exporter's still-open page uses the same own READY job.
    # Require a concrete authorization response (never accept a 5xx, timeout, 401
    # or merely disabled button), a DENIED UI state, and no browser download.
    unexpected_files = []
    exporter.on("download", unexpected_files.append)
    try:
        denied = await action(exporter, button(job, "领取XLSX"), gov+"/export/download", "GET", ids)
        check("json" in denied.headers.get("content-type","").lower(), "denial did not return JSON")
        check(not denied.headers.get("content-disposition"), "denial returned a file attachment")
        envelope = await denied.json()
        check(denied.status in (200,403) and envelope.get("code") in (1050810043,403),
              "not an explicit project permission denial")
        await expect(job.locator("td").nth(2)).to_have_text("DENIED")
        check(not unexpected_files, "denied click still delivered a file")
    finally:
        exporter.remove_listener("download", unexpected_files.append)
    return {"release_id": rid, "job_id": jid, "revoked_grant_id": gid, "workbook": book,
            "positive_state":"READY", "negative_state":"DENIED", "denial_code": envelope["code"]}
