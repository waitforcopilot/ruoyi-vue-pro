#!/usr/bin/env python3
"""Two opt-in HRM Playwright regressions against disposable local TEST projects only."""

from __future__ import annotations

import argparse
import asyncio
from importlib import import_module
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import tempfile
from urllib.parse import urlsplit

from playwright.async_api import TimeoutError as BrowserTimeout, async_playwright

REPO = Path(__file__).resolve().parents[2]
CASES = {
    'review': 'playwright_workbench_review',
    'release': 'playwright_workbench_release',
}
PROJECT_LIST = '/hrm/payroll/requirement-project/list'


def loopback_url(value: str, *, api: bool = False) -> str:
    """Accept literal IPv4/IPv6 loopback only; no aliases, redirects or URL credentials."""
    parts = urlsplit(value)
    if (
        parts.scheme != 'http'
        or parts.hostname not in {'127.0.0.1', '::1'}
        or not parts.port
        or parts.path.rstrip('/') != ('/admin-api' if api else '')
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError('Use an explicit http loopback host and port, without credentials')
    return value.rstrip('/')


def outside_checkout(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise ValueError('Keep fixtures and artifacts outside the repository')
    return resolved


def validate_case(fixture, case):
    def positive(obj, key):
        if not isinstance(obj, dict) or type(obj.get(key)) is not int or obj[key] <= 0:
            raise ValueError('Missing or invalid positive TEST fixture ID')
        return obj[key]

    if case == 'review':
        item = fixture['review']
        positive(item, 'requirement_id')
        if positive(item, 'editor_id') == positive(item, 'reviewer_id'):
            raise ValueError('Review actors must be distinct')
        code = item.get('requirement_code')
        if not isinstance(code, str) or not code.strip():
            raise ValueError('Missing TEST requirement code')
    elif case == 'release':
        positive(fixture, 'exporter_user_id')
        if positive(fixture, 'exporter_grant_id') != positive(fixture, 'confirm_revoke_grant'):
            raise ValueError('Revocation confirmation does not match TEST grant')
        marker = fixture.get('exporter_grant_evidence')
        if not isinstance(marker, str) or not re.fullmatch(r'TEST_PW_DISPOSABLE[A-Za-z0-9_.:-]{1,100}', marker):
            raise ValueError('Invalid disposable grant marker')
    else:
        raise ValueError('Unknown case')


class Blocked(AssertionError):
    """An explicit, recognized unmet prerequisite, never a business verdict."""
    def __init__(self, phase):
        self.phase = phase
        super().__init__(phase)


def classify(error, phase):
    if isinstance(error, Blocked):
        return 'BLOCKED', error.phase
    if phase == 'fixture_guard' and isinstance(error, AssertionError):
        return 'BLOCKED', phase
    if phase == 'workflow' and isinstance(error, AssertionError):
        return 'FAILED', phase
    return 'TOOL_ERROR', phase


def load_fixture(path: Path, case: str) -> dict:
    path = outside_checkout(path)
    record = path.stat()
    if not stat.S_ISREG(record.st_mode) or record.st_mode & 0o077:
        raise ValueError('Fixture must be a regular file with chmod 600')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('isolated_test_environment') is not True:
        raise ValueError('Require explicit disposable TEST environment flag')
    fixture = value['cases'][case]
    if type(fixture['project_id']) is not int or fixture['project_id'] <= 0:
        raise ValueError('Project ID must be a positive integer')
    if not re.fullmatch(r'TEST_PW_[A-Z0-9_]+', fixture['project_key']):
        raise ValueError('Require a dedicated TEST_PW_ project key')
    if not isinstance(fixture['project_name'], str) or not fixture['project_name'].startswith('TEST PW '):
        raise ValueError('Require a dedicated TEST PW project name')
    if type(value['tenant_id']) is not int or value['tenant_id'] <= 0:
        raise ValueError('Tenant ID must be a positive integer')
    required = {'editor', 'reviewer'} if case == 'review' else {'publisher', 'exporter'}
    if not required.issubset(value['accounts']):
        raise ValueError('Missing dedicated accounts for selected case')
    if not isinstance(value['tenant_name'], str) or not value['tenant_name'].strip():
        raise ValueError('Tenant name cannot be blank')
    users = []
    for role, account in value['accounts'].items():
        if not re.fullmatch(r'[a-z][a-z_]+', role):
            raise ValueError('Invalid fixture role')
        if not re.fullmatch(r'hrmpw[a-z0-9_]+', account['username']):
            raise ValueError('Require distinct dedicated hrmpw* browser accounts')
        users.append(account['username'])
        if not re.fullmatch(r'HRM_PW_[A-Z0-9_]+', account['password_env']):
            raise ValueError('Supply passwords via private HRM_PW_* environment variables')
    if len({name.casefold() for name in users}) != len(users):
        raise ValueError('Roles must not share a browser account')
    validate_case(fixture, case)
    loopback_url(value['frontend_url'])
    loopback_url(value['api_url'], api=True)
    return value


def endpoint_origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port


class Harness:
    def __init__(self, browser, config: dict, output_dir: Path):
        self.browser = browser
        self.config = config
        self.base_url = loopback_url(config['frontend_url'])
        self.api_url = loopback_url(config['api_url'], api=True)
        self.origins = {endpoint_origin(self.base_url), endpoint_origin(self.api_url)}
        self.output_dir = output_dir
        self._sessions = {}

    async def route(self, route) -> None:
        url = route.request.url
        if endpoint_origin(url) in self.origins:
            await route.continue_()
        else:
            await route.abort()

    async def page(self, role: str):
        """Create a distinct logged-in browser context; never share role state."""
        try:
            return await self._login(role)
        except BrowserTimeout:
            raise Blocked('authentication') from None

    async def _login(self, role):
        account = self.config['accounts'][role]
        password = os.environ.get(account['password_env'])
        if not password:
            raise Blocked('credentials')
        context = await self.browser.new_context(
            accept_downloads=True, service_workers='block', viewport={'width': 1440, 'height': 1000}
        )
        await context.route('**/*', self.route)
        page = await context.new_page()
        page.set_default_timeout(15_000)
        await page.goto(self.base_url + '/login?redirect=/hrm-payroll/review', wait_until='domcontentloaded')
        await page.locator('input[placeholder="请输入租户名称"]:visible').fill(self.config['tenant_name'])
        await page.locator('input[placeholder="请输入用户名"]:visible').fill(account['username'])
        await page.locator('input[placeholder="请输入密码"]:visible').fill(password)
        # Read the response before showing it to the app: the immediate post-login
        # navigation can discard Chromium's Network.getResponseBody reference.
        token = None
        pattern = '**/admin-api/system/auth/login'

        async def capture_login(route):
            nonlocal token
            if endpoint_origin(route.request.url) not in self.origins:
                await route.abort()
                return
            if route.request.method != 'POST':
                await route.fallback()
                return
            response = await route.fetch(max_redirects=0, max_retries=0)
            try:
                if response.ok:
                    envelope = await response.json()
                    data = envelope.get('data') if envelope.get('code') == 0 else None
                    if isinstance(data, dict):
                        token = data.get('accessToken')
                await route.fulfill(response=response)
            finally:
                await response.dispose()

        await page.route(pattern, capture_login)
        try:
            await page.get_by_role('button', name='登录', exact=True).click()
            await page.wait_for_url(lambda url: endpoint_origin(url) == endpoint_origin(self.base_url)
                                    and '/login' not in urlsplit(url).path)
        finally:
            await page.unroute(pattern, capture_login)
        if not isinstance(token, str) or not token:
            raise Blocked('authentication')
        self._sessions[page] = token
        return page

    def auth(self, page) -> dict:
        return {'Authorization': f'Bearer {self._sessions[page]}', 'tenant-id': str(self.config['tenant_id'])}

    async def assert_project(self, page, fixture: dict) -> dict:
        """Check server project name, TEST key and exact ID before the first mutation."""
        response = await page.request.get(
            self.api_url + PROJECT_LIST, headers=self.auth(page), max_redirects=0
        )
        if not response.ok:
            raise Blocked('project_guard')
        payload = await response.json()
        rows = payload.get('data') if payload.get('code') == 0 else None
        if not isinstance(rows, list):
            raise Blocked('project_guard')
        matches = [
            item for item in rows
            if item.get('id') == fixture['project_id']
            and item.get('projectKey') == fixture['project_key']
            and item.get('name') == fixture['project_name']
        ]
        if len(matches) != 1:
            raise Blocked('project_guard')
        return matches[0]


async def run_case(args, config: dict, output_dir: Path, progress: dict) -> dict:
    fixture = config['cases'][args.case]
    roles = ('editor', 'reviewer') if args.case == 'review' else ('publisher', 'exporter')
    if not all(os.environ.get(config['accounts'][role]['password_env']) for role in roles):
        raise Blocked('credentials')
    for key in ('frontend_url', 'api_url'):
        parts = urlsplit(config[key])
        try:
            with socket.create_connection((parts.hostname, parts.port), timeout=3):
                pass
        except OSError:
            raise Blocked('service_readiness') from None
    progress['phase'] = 'browser_setup'
    module = import_module(CASES[args.case])
    async with async_playwright() as engine:
        options = {'headless': not args.headed}
        if args.chromium_executable:
            options['executable_path'] = str(args.chromium_executable)
        browser = await engine.chromium.launch(**options)
        try:
            harness = Harness(browser, config, output_dir)
            progress['phase'] = 'fixture_guard'
            harness.begin_assertions = lambda: progress.update(phase='workflow')
            result = await module.run(harness, fixture)
            if not isinstance(result, dict):
                raise RuntimeError('Workflow did not return structured evidence')
            return result
        finally:
            await browser.close()


def record_failure(output, case, status, phase):
    # Never persist exception text, URLs, response bodies or credentials.
    (output / 'result.json').write_text(json.dumps(
        {'case': case, 'passed': False, 'status': status, 'phase': phase}), encoding='utf-8')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', required=True, choices=CASES)
    parser.add_argument('--fixture', required=True, type=Path)
    parser.add_argument('--evidence-parent', type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument('--chromium-executable', type=Path)
    parser.add_argument('--headed', action='store_true')
    parser.add_argument('--check-config', action='store_true', help='validate fixture shape and local endpoints without a browser')
    args = parser.parse_args()

    output = None
    progress = {'phase': 'configuration'}
    try:
        if not args.check_config:
            parent = outside_checkout(args.evidence_parent)
            output = Path(tempfile.mkdtemp(prefix=f'hrm-pw-{args.case}-', dir=parent))
        config = load_fixture(args.fixture, args.case)
        loopback_url(config['frontend_url'])
        loopback_url(config['api_url'], api=True)
        if args.check_config:
            print(f'{args.case}: TEST configuration syntax OK; workflow not executed')
            return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        if output is not None:
            record_failure(output, args.case, 'BLOCKED', 'configuration')
        print(f'{args.case}: BLOCKED (configuration)', file=sys.stderr)
        return 2

    try:
        result = asyncio.run(run_case(args, config, output, progress))
    except Exception as error:
        status, phase = classify(error, progress['phase'])
        record_failure(output, args.case, status, phase)
        print(f'{args.case}: {status} ({phase}); result: {output}', file=sys.stderr)
        return 1
    (output / 'result.json').write_text(
        json.dumps({'case': args.case, 'status': 'PASS', 'phase': 'complete', 'passed': True,
                    'evidence': result}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{args.case}: PASS; result: {output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
