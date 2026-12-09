# HRM 工作台两条 Playwright 回归

基线：work / 34cbbd4fc0852c89fd9aabd2ea00eb4c85462594。本补丁调整测试入口、证据汇总和运行说明，不改产品逻辑；保留旧门禁模式，新增显式全量模式。

| 场景 | 实际浏览器动作和通过条件 |
| --- | --- |
| review | 两个独立账号读取已签字的同一 TEST 需求。编辑者缺“异议下一步”不能保存，第二会话读回版本不变；补齐后异议使旧签字失效；编辑者修改规格并提交重审，真正被分派的另一个人重新确认；历史保留旧签字，新签字绑定新语义版本。 |
| release | 两个独立账号。发布者用已有合成授权完成预检查并发布 TEST 基线；导出者生成任务到 READY、领取并验证 XLSX 六表、八列标题、项目/发布ID、TEST标记和导出者。发布者撤销预先标记的一条测试专用授权；原导出会话再次通过正常界面领取同一个任务，明确拒绝、状态 DENIED、且不返回文件。 |

## 一次性隔离环境

1. 按[本地运行交接](hrm-local-runtime-handover-20261017.md)准备**新建、用完可丢弃**的测试租户/数据库、Redis、后端和前端。不要对已有库执行 --fresh。关闭邮件、短信及非必要调度；只在本机回环地址提供服务。入口继承原测试脚本的真实登录方式，验收租户应关闭图形验证码；不要改变正式环境的验证设置。
2. 从真实工作台用 TEST 数据准备两个不同项目，名称以 TEST PW 加空格开头，项目键为 TEST_PW_ 加大写字母、数字或下划线。使用分离的 hrmpw* TEST 用户。账号需有对应实际菜单及项目动作授权，不用管理员账号代替业务角色。两条脚本均会先按真实 API 授权列表核对项目 ID、键与名称。
3. **review**：准备一条描述以 TEST-PW- 开头且字段完整的需求。可选仅改菜单导航、无业务数据依赖的显式“不适用”样例，填写适用性理由。编辑账号有同范围阅读/编辑能力；评审账号是自己被有效分派并已签过第一次的评审者。读取需求 ID、编号及双方用户 ID 作为夹具。用例留下异议、重审和新签字历史，不回滚历史；重新执行前使用新夹具。
4. **release**：项目必须预检查可发布且已有 TEST 合成授权根及有效 TEST 决议、完整纳入项及证据，无开放阻断。发布者能发布并管理成员。独立导出用户拥有一个有效、不可转授权且没有生效子授权的 READ + EXPORT 叶子授权，必须由测试授予人标上唯一 evidence（例如 TEST_PW_DISPOSABLE:RUN001），不能是普通用户权限。将该授权 ID 同时填入 exporter_grant_id 和 confirm_revoke_grant。测试成功会消耗这条授权，留下 TEST 发布及任务记录。不能用真实条款、真实员工信息或用生产账号替代。可参照[历史受控 TEST 回归](hrm-payroll-prd04-full-regression-fix-report-20261024.md)的角色和顺序，不照抄历史 ID 或密码。

## 夹具和运行方式

把下面 JSON 存到**仓库外**，chmod 600，并把示例 ID/名称换成实际新建的合成夹具。两条用例可分别配置、运行；当前用例填所需的角色即可。

```json
{
  "isolated_test_environment": true,
  "frontend_url": "http://127.0.0.1:4173",
  "api_url": "http://127.0.0.1:48080/admin-api",
  "tenant_name": "芋道源码",
  "tenant_id": 1,
  "accounts": {
    "editor": {"username": "hrmpw_editor", "password_env": "HRM_PW_EDITOR_PASSWORD"},
    "reviewer": {"username": "hrmpw_reviewer", "password_env": "HRM_PW_REVIEWER_PASSWORD"},
    "publisher": {"username": "hrmpw_publisher", "password_env": "HRM_PW_PUBLISHER_PASSWORD"},
    "exporter": {"username": "hrmpw_exporter", "password_env": "HRM_PW_EXPORTER_PASSWORD"}
  },
  "cases": {
    "review": {
      "project_id": 301, "project_key": "TEST_PW_REVIEW_001", "project_name": "TEST PW review 001",
      "review": {"requirement_id": 901, "requirement_code": "CUSTOM-0007", "editor_id": 401, "reviewer_id": 402}
    },
    "release": {
      "project_id": 302, "project_key": "TEST_PW_RELEASE_001", "project_name": "TEST PW release 001",
      "exporter_user_id": 404, "exporter_grant_id": 501, "confirm_revoke_grant": 501,
      "exporter_grant_evidence": "TEST_PW_DISPOSABLE:RUN001"
    }
  }
}
```

在隔离 Python 环境内，从仓库根目录运行。用终端秘密输入或测试环境密钥机制设置四个 HRM_PW_*_PASSWORD 环境变量；不要写入 JSON、Shell 历史、仓库、报告或传给他人。

```bash
python3 -m pip install -r scripts/hrm/requirements-runtime.txt
python3 -m playwright install chromium
python3 -m unittest discover -s scripts/hrm -p test_playwright_workbench.py -v
python3 scripts/hrm/playwright_workbench.py --case review --fixture "$HRM_PW_FIXTURE" --check-config
python3 scripts/hrm/playwright_workbench.py --case release --fixture "$HRM_PW_FIXTURE" --check-config
python3 scripts/hrm/playwright_workbench.py --case review --fixture "$HRM_PW_FIXTURE"
python3 scripts/hrm/playwright_workbench.py --case release --fixture "$HRM_PW_FIXTURE"
```

可通过 --headed 或 --chromium-executable 指定已安装的 Chromium。执行后查看输出指向的私有 result.json。只有退出码 0 且 result.json 的 passed 为 true 才代表完整浏览器断言通过；配置检查、脚本导入、工作簿离线核对都不是端到端实跑。临时 XLSX 在校验后删除，结果只保存摘要与合成 ID，不保存密码、会话、附件原件或浏览器状态。若失败，检查私有测试环境是否具备前述真实菜单和授权，勿放宽正式权限来获得通过。

## 全量复跑：务必在门禁持有服务期间运行

只执行旧的 `runtime_gate.py` 是 **legacy** 模式：7 种旧流程、8 次调用（基础工资和人事变体各一次）；不含 19 路由或上面的两条工作台用例。退出时无论是否成功，门禁都会停止自己启动的前后端。**不能**在它返回后用保留的 state 接着跑浏览器。不要复用旧数据库、fixture、空缓存以外的 Redis，或在正式环境重放。

1. 按本地运行交接在授权机器准备 backend JAR、已构建 UI、可用 Chromium、指定容器中的隔离 MySQL（门禁创建全新 `hrm_remediation_*` 库）、专用的空 Redis 索引，确保前端/后端端口未占用。若地址是默认值以外的 MySQL/Redis，请按实际隔离配置传入 `--mysql-port`、`--redis-port`、`--redis-database`。必须由操作者确认本地 Docker 的固定容器名 `codex-ruoyi-mysql` 确实属于本次专用隔离实例（不是现有业务实例），仅将 3306/tcp 精确发布为 `127.0.0.1:<mysql-port>`；需要本地 `mysql` 客户端且与门禁 JDBC 相同的本机测试 root 空密认证可用。不要放宽业务实例认证。先在同一 shell 安全地设置**工作台四个账号及独立 PRD 测试账号规划使用**的密码环境变量，不在命令行、文件或报告中填明文。
2. 从仓库根执行下列命令；第二个受控本机终端用于在门禁提示就绪后创建工作台专用夹具。过期、失败或中断直接换一次性库、输出和授权；不清空已有库来重跑。

```bash
umask 077
RUN=$(mktemp -d)
# BUILT_UI 是已编译前端目录；提供与本机 Chromium 对应的可执行路径。
export HRM_CHROMIUM_PATH=/usr/bin/chromium
# 核实这里确为本次专用实例后，再填入其完整 64 位容器 ID；旧模式同样必须提供。
# 用 docker inspect --format '{{.Id}}' codex-ruoyi-mysql 只读取 ID。
export HRM_GATE_MYSQL_CONTAINER_ID='<已核实的本次专用容器完整ID>'
python3 -B scripts/hrm/runtime_gate.py \
  --database "hrm_remediation_$(date +%s)_$RANDOM" --ui-dir "$BUILT_UI" \
  --output-dir "$RUN/results" --full-workbench-fixture "$RUN/ready.json" \
  --fixture-wait-seconds 3600
```

3. 门禁在它**新建的库**上准备八次旧流程所需的 base/personnel/tax/bonus/attendance 夹具。19 路由使用本轮生成的合成操作员。它完成这两组后会明确提示等待夹具，并在本机控制台给出**私有 TEST state 位置**。操作员在门禁仍在线时，用此新栈的管理员建立上文指定的四个隔离账号及两个不同 TEST 项目、分派和一次性授权；另外按下节准备第 3 个独立空 PRD 项目及第 5 个账号；后续实际验证用的是指定的分离测试角色，不是管理员。只在新栈上操作。把填入本轮 ID 的 JSON 先写到 `$RUN/staging.json`、`chmod 600`，完成后 `mv "$RUN/staging.json" "$RUN/ready.json"`。夹具位置必须在输出目录之外。门禁把原子交付的配置仅复制到仓库外 0700 私有会话目录供新流程共用，不复制进回归结果包。必须在同一私有目录内原子改名；第二个终端请先使用相同的绝对 `RUN` 值。启动时该目标必须不存在。默认等待 300 秒，上限 3600 秒；0 表示不等。
4. 只有全量模式返回 0、**本轮**唯一目录内总表 `browser-suite.json` 的 status 为 PASS（19 路由 + 8 旧流程变体 + 2 工作台 = **29 检查实例 / 11 个浏览器子进程**）、`gate-result.json` 的 `browserMode:full` 和 `passed:true` 才共同支持此次范围内的产品回归通过。单个 smoke 证明已登录路由及错误检查，不代表该页所有功能。非零、缺证据、摘要 INCOMPLETE/BLOCKED、单项 NOT_RUN 均不能签署产品通过。查看每项 ID 和私有相对证据路径/哈希；不要传播原始旧版工资、屏幕或角色夹具。缺少前置时保留本轮脱敏摘要并更换授权测试环境。单元测试通过只证明**测试工具**，不代表产品验收。门禁关闭自己创建的服务；使用环境的负责人按原有流程处置测试库、专用缓存与私有证据，门禁不会自动删除库或清空缓存。

**双端身份与新鲜证据：** 两种门禁模式均在建库前校验本地 Docker、固定容器名称和完整 ID、运行状态，以及唯一的回环端口绑定。通过容器内的 MySQL 客户端与宿主机 JDBC 目标的同一 TCP 地址只读查询 `@@server_uuid`，缺少客户端或两者不一致立即中止；即使通过也仍须由 migration 的 `--fresh` 证明库名不存在。不要切换 Docker 上下文或更换、重启容器直至整轮结束。全量模式两个工作台子进程分别写入新建的 0700 调用目录；旧目录、无新报告的 RC 0、软链、硬链或目录身份不符均不能为本轮记 PASS。

## 项目级 PRD 初始化与需求清单导出（API 门禁，不计入 11 个浏览器调用）

旧测试的全局 `POST /hrm/payroll/requirement/initialize` 不适用于当前权限模型。legacy 模式用 `smoke_api.py --catalog-only` 保留真实认证、只读 API 和薪资目录幂等检查；其摘要明确 PRD 项目初始化未执行。全量模式另外执行下面的项目级检查，缺角色/夹具/证据不能得到总体验收通过。

在同一份 0600 JSON 增加：
- `accounts.prd`：例如 `{"username":"hrmpw_prd","password_env":"HRM_PW_PRD_PASSWORD"}`，在**启动门禁前**安全设置该环境变量。此角色独立于四个浏览器角色，不使用 admin。
- `cases.smoke_prd`：例如 `{"project_id":303,"project_key":"TEST_PW_PRD_RUN001","project_name":"TEST PW PRD run001","confirm_empty_project_id":303}`。替换为新栈内实际 ID、键和名称；该项目不能与其他用例共用。
- 必须已有经过正常业务授权、可创建 TEST 合成项目的操作者及有效创建范围（creationAuthority）；在本次空库内通过批准流程建立**空项目**，确保测试账号有完整项目 READ/EDIT/EXPORT 及相应菜单权限。技术管理员身份不是创建审批根，不应为通过门禁去插入授权行、修改现有业务角色或使用已有项目。若无法正常提供此授权，记录阻塞。
- 全量命令在门禁停止前以 `prd` 身份核对授权项目 ID/键/名称、要求列表为空；首次按 projectId 初始化恰好 46 个指定模板候选，再执行一次应新增 0 且 46 个实际行 ID 不变。按相同 projectId 导出 XLSX 并核对每行项目与需求编号。门禁只写本轮私有 `project-prd-smoke.json` 摘要；没有它不能签署全量通过。再次执行必须提供另一全新、明确授权的空项目。
- 单独在已运行、本机专用隔离栈验证该 API 检查：`python3 -B scripts/hrm/smoke_api.py --initialize --project-fixture "$HRM_PW_FIXTURE"`。这条命令不是浏览器回归，不能代替 29 项。
