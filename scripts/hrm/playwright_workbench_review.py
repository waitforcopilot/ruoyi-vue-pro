"""WB-04: real UI edits by an editor followed by independent re-confirmation.

Fixture: fixture["review"] has positive integer requirement_id, editor_id, reviewer_id,
and requirement_code. Use a designated editable TEST-PW- row with complete fields,
initially validly confirmed by that same assigned reviewer. Writes three historical
versions to that disposable requirement; does not erase them or touch role grants.
"""
import json
import re

from playwright.async_api import expect


def _require(value, message):
    if not value:
        raise AssertionError(message)


def _positive(value):
    return type(value) is int and value > 0


async def _row(h, page, f, cfg, status):
    await page.goto(f"{h.base_url.rstrip('/')}/hrm-payroll/review?projectId={f['project_id']}&module=COL")
    await h.assert_project(page, f)
    search = page.get_by_role("textbox", name="查找需求")
    await search.fill(cfg["requirement_code"])
    await page.get_by_role("button", name="应用筛选", exact=True).click()
    table = page.locator('[aria-label="真实需求清单"]')
    row = table.get_by_role("row").filter(has=page.get_by_role(
        "cell", name=cfg["requirement_code"], exact=True))
    await expect(row).to_have_count(1)
    await expect(row.get_by_role("cell", name=str(cfg["requirement_id"]), exact=True).first).to_be_visible()
    await expect(row.get_by_role("cell", name=status, exact=True)).to_be_visible()
    # Avoid touching arbitrary real records even if a fixture ID points at one.
    await expect(row.get_by_role("cell", name=re.compile(r"^TEST-PW-"))).to_have_count(1)
    return row


async def _history(page, row, f, cfg):
    await row.get_by_role("button", name="历史/比较", exact=True).click()
    dialog = page.get_by_role("dialog", name="真实历史与版本差异")
    await expect(dialog.locator(".source-card").first).to_be_visible()
    out = {}
    for card in await dialog.locator(".source-card").all():
        heading = re.fullmatch(r"版本(\d+)\s*·\s*操作人(\d+)",
                               (await card.locator("strong").inner_text()).strip())
        if not heading:
            continue  # An older migrated row may have no recorded actor.
        version, actor = map(int, heading.groups())
        record = json.loads(await card.locator("pre").inner_text())
        _require(record["id"] == cfg["requirement_id"] and record["projectId"] == f["project_id"]
                 and record["code"] == cfg["requirement_code"] and record["version"] == version,
                 "History belongs to a different requirement/project/version")
        _require(version not in out, "Duplicate version in UI history")
        out[version] = (record, actor)
    await dialog.get_by_role("button", name="关闭历史", exact=True).click()
    _require(out, "No version and actor snapshots in UI history")
    return out


def _signed(row, cfg):
    stamp = json.loads(row["confirmedTupleJson"] or "{}")
    return (row["status"] == "CONFIRMED" and row["confirmedBy"] == cfg["reviewer_id"]
            and row["reviewerId"] == cfg["reviewer_id"] and bool(row["confirmedAt"])
            and stamp.get("confirmedBy") == cfg["reviewer_id"]
            and stamp.get("requirementId") == cfg["requirement_id"]
            and stamp.get("semanticVersion") == row["semanticVersion"])


async def _dialog(page, row):
    await row.get_by_role("button", name="编辑意见", exact=True).click()
    d = page.get_by_role("dialog", name="页面意见与业务场景")
    await expect(d).to_be_visible()
    return d


async def _select_status(page, dialog, label):
    await dialog.get_by_role("combobox", name="功能评审状态").click()
    await page.get_by_role("option", name=label, exact=True).click()


async def run(h, fixture):
    cfg = fixture["review"]
    _require(all(_positive(cfg.get(key)) for key in ("editor_id", "reviewer_id", "requirement_id"))
             and _positive(fixture["project_id"]) and cfg["editor_id"] != cfg["reviewer_id"]
             and isinstance(cfg.get("requirement_code"), str) and bool(cfg["requirement_code"].strip())
             and fixture["project_name"].startswith("TEST"), "Unsafe or incomplete WB-04 TEST fixture")
    editor, reviewer = await h.page("editor"), await h.page("reviewer")
    _require(editor.context is not reviewer.context, "Two independent authentication contexts required")
    # Check both roles can see the same isolated, currently signed item before editing.
    await _row(h, reviewer, fixture, cfg, "已确认")
    row = await _row(h, editor, fixture, cfg, "已确认")
    original = await _history(editor, row, fixture, cfg)
    v0 = max(original)
    start = original[v0][0]
    _require(_signed(start, cfg) and start["description"].startswith("TEST-PW-"),
             "Requires an assigned, currently confirmed, synthetic test row")
    h.begin_assertions()  # TEST prerequisites independently checked; business assertions follow.
    marker = f"TEST-PW-{cfg['requirement_id']}-v{v0}"
    d = await _dialog(editor, row)
    await _select_status(editor, d, "有异议")
    await d.get_by_role("textbox", name="依据或异议说明").fill(marker + " 核对异常输入")
    await d.get_by_role("spinbutton", name="异议责任人ID").fill(str(cfg["editor_id"]))
    next_step = d.get_by_role("textbox", name="异议下一步")
    await next_step.fill("")
    save = d.get_by_role("button", name="保存意见", exact=True)
    await save.click()
    await expect(d.get_by_text("请填写异议下一步", exact=True)).to_be_visible()
    await expect(next_step).to_have_value("")
    # Independently prove failed validation did not persist a new version.
    observed = await _history(reviewer, await _row(h, reviewer, fixture, cfg, "已确认"), fixture, cfg)
    _require(max(observed) == v0 and _signed(observed[v0][0], cfg), "Invalid edit persisted")
    await next_step.fill(marker + " 编辑者修订后由分派人复核")
    await save.click()
    await expect(d).not_to_be_visible()
    row = await _row(h, editor, fixture, cfg, "有异议")
    disputed = await _history(editor, row, fixture, cfg)
    v1 = max(disputed)
    first, actor = disputed[v1]
    _require(v1 == v0 + 1 and actor == cfg["editor_id"] and first["status"] == "DISPUTED"
             and first.get("confirmedBy") is None and not first.get("confirmedTupleJson"),
             "Dispute did not invalidate the preceding signature")
    d = await _dialog(editor, row)
    await _select_status(editor, d, "评审中")
    await d.get_by_role("textbox", name="期望行为").fill(marker + " 更正异常输入后要求独立复核")
    await d.get_by_role("button", name="保存意见", exact=True).click()
    await expect(d).not_to_be_visible()
    row = await _row(h, reviewer, fixture, cfg, "评审中")
    reviewed = await _history(reviewer, row, fixture, cfg)
    v2 = max(reviewed)
    revision, actor = reviewed[v2]
    _require(v2 == v1 + 1 and actor == cfg["editor_id"] and revision["status"] == "REVIEWING"
             and revision["semanticVersion"] > start["semanticVersion"]
             and marker in json.loads(revision["businessContextJson"])["expected"]
             and revision.get("confirmedBy") is None and not revision.get("confirmedTupleJson"),
             "Edited specification was not durably saved as unsigned pending re-review")
    await row.get_by_role("button", name="本人确认", exact=True).click()
    box = reviewer.locator(".el-message-box").filter(has_text=f"本人确认需求{cfg['requirement_id']}的当前版本{v2}？")
    await box.get_by_role("button", name="确定", exact=True).click()
    # Wait for app save/reload before doing an independent navigation in the other session.
    await expect(row.get_by_role("cell", name="已确认", exact=True)).to_be_visible()
    final = await _history(editor, await _row(h, editor, fixture, cfg, "已确认"), fixture, cfg)
    v3 = max(final)
    signed, who = final[v3]
    _require(v3 == v2 + 1 and who == cfg["reviewer_id"] and _signed(signed, cfg)
             and signed["semanticVersion"] == revision["semanticVersion"]
             and _signed(final[v0][0], cfg) and final[v0][0]["confirmedTupleJson"] == start["confirmedTupleJson"]
             and not final[v1][0].get("confirmedTupleJson") and not final[v2][0].get("confirmedTupleJson"),
             "Missing independent signature on revised version or historical signatures mutated")
    return {"flow": "review", "requirement_id": cfg["requirement_id"], "versions": [v0, v1, v2, v3],
            "states": ["CONFIRMED", "DISPUTED", "REVIEWING", "CONFIRMED"],
            "invalid_edit_did_not_persist": True, "old_signature_preserved_in_history": True}
