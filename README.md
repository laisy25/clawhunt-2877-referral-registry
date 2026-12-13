# 转介绍人登记接口（会员一键开通 · 外部个人核验 · 规则版本同意）

商务会员空间平台的「渠道与转介绍结算」模块本单交付：两类转介绍人的登记、奖励规则版本同意、
员工人工核验。技术栈 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16。

- 只用虚构测试数据，不含任何真实个人信息或企业信息，交付物不出现客户名称。
- 依赖 S2-IAM（统一身份）的登录态解析先用桩实现，对接点见「第六节」。
- 短信通道为境内服务商接口桩，不向境外发送任何数据。

## 一、业务规则（本单实现的硬约束）

| 规则 | 行为 | 错误码 |
| --- | --- | --- |
| 员工 / 招商业务员不能开通转介绍人 | 开通接口直接拒绝，不落库 | 403 `STAFF_NOT_ELIGIBLE` |
| 同一手机号只能登记一个外部转介绍人 | 第二次登记拒绝；库里另有部分唯一索引兜底 | 409 `PHONE_ALREADY_REGISTERED` |
| 奖励规则发新版后，未重新勾选同意不得报备 | 报备前置校验 `accepted_rule_version == 当前版本` | 409 `RULE_REACCEPT_REQUIRED` |
| 未核验的外部转介绍人可报备、奖励暂缓 | 报备入库但 `reward_status=deferred`、`settlement_eligible=false`，不进结算候选 | 201（不进入结算） |

核验只影响核验之后的报备：`reward_status` 与 `settlement_eligible` 在报备写入时按当时的
`real_name_verified` 快照，先前那条 deferred 不会追溯改成可结算（要补发走运营复核，不在本单）。

两类 409 共用同一个状态码，按 `error.code` 区分：`PHONE_ALREADY_REGISTERED`（手机号重复）与
`RULE_REACCEPT_REQUIRED`（未重新同意新版规则），另有 `RULE_VERSION_MISMATCH` / `RULE_VERSION_CONFLICT`
也是 409。外部登记前会先把手机号归一化（全角转半角、去空格/连字符、去 +86 / 0086 前缀）再查重与入库，
`+86 138-0000-0001` 与 `13800000001` 视为同一号码。

外部转介绍人的 `report_token` 是长期有效的报备凭证（不以过期时间换取可用性，因为外部个人没有账号可找回）；
风险与处置：泄露时由运营更新 `report_token_hash` 轮换，转介绍人停用即失效。若客户要求强制过期，
需要二期加短信改绑流程，不在本单。

其余错误码：401 `UNAUTHENTICATED` / `INVALID_TOKEN` / `INVALID_REFERRER_TOKEN`，
403 `MEMBER_REQUIRED` / `ROLE_NOT_ALLOWED` / `REFERRER_INACTIVE`，
404 `NOT_REGISTERED` / `REFERRER_NOT_FOUND`，
409 `RULE_VERSION_MISMATCH` / `RULE_VERSION_CONFLICT` / `VERIFY_NOT_APPLICABLE`，
422 `INVALID_PHONE` / `INVALID_ID_NUMBER` / `AGREEMENT_REQUIRED` / `INVALID_SUBJECT`，
400 `SMS_CODE_INVALID` / `SMS_CODE_NOT_SENT` / `SMS_CODE_EXPIRED`。

错误响应统一 `{"error": {"code": "...", "message": "...", ...}}`，调用方按 `code` 分支，不解析中文文案。

## 二、接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/ref/sms-codes` | 发送短信验证码（境内通道桩，202） |
| GET | `/api/ref/reward-rules/current` | 当前生效奖励规则版本 |
| POST | `/api/ref/referrers/me/activate` | 会员一键开通（201；重复开通 200 幂等） |
| POST | `/api/ref/referrers/me/accept-rule` | 会员重新勾选同意当前规则版本 |
| GET | `/api/ref/referrers/me` | 登记状态、已同意版本、是否需重新同意 |
| POST | `/api/ref/referrers/me/reports` | 会员报备（受规则版本门禁） |
| POST | `/api/ref/referrers/external` | 外部个人登记（201，返回一次性报备令牌） |
| POST | `/api/ref/referrers/external/accept-rule` | 外部转介绍人重新同意（`X-Referrer-Token`） |
| POST | `/api/ref/referrers/external/reports` | 外部报备（`X-Referrer-Token`，受同一门禁） |
| POST | `/api/admin/ref/referrers/{id}/verify` | 员工人工核验（`real_name_verified=true`） |
| GET | `/api/admin/ref/settlement/eligible` | 结算候选取数口：只出 `settlement_eligible=true` 的报备 |
| POST | `/api/admin/ref/referrers/{id}/rotate-token` | 轮换外部转介绍人的报备令牌（旧令牌立即失效） |
| POST | `/api/admin/ref/reward-rules` | 发布新的奖励规则版本 |

会员开通请求体：`{"accepted_rule_version": 1, "agree": true}`。
外部登记请求体：`{"name", "phone", "sms_code", "id_number", "accepted_rule_version", "agree"}`。
外部登记的响应里 `report_token` 只出现这一次，库里只存 `sha256`，之后报备靠它认人。

## 三、目录

```
app/
  config.py       只从环境变量读；密钥格式非法即启动失败（ConfigError）
  db.py           引擎惰性创建，get_session 依赖可被测试覆盖
  models.py       5 张表：规则版本 / 转介绍人 / 同意记录 / 报备 / 核验事件
  crypto.py       AES-256-GCM 证件号密文、HMAC 查重指纹、掩码
  validators.py   手机号、姓名、18 位身份证（GB 11643 校验位 + 出生日期）
  iam.py          S2-IAM 桩（token → member_id / display_name / roles）
  sms.py          境内短信通道桩（TTL、5 次错误作废、单次有效）
  schemas.py      请求体（extra=forbid）
  deps.py         会话、登录态、外部报备令牌、短信桩注入
  api/routes.py   路由（只做协议转换）
  services/referrers.py  领域逻辑与三条硬规则
  main.py         create_app()
migrations/       Alembic（0001_referral_registry）
scripts/
  refresh_evidence.py  跑全量 pytest 写 evidence/tests.txt（UTF-8 / LF）
  demo_http.py         起 uvicorn + httpx 真打一遍主流程，写 evidence/http-demo.txt
  verify_acceptance.py 只走 HTTP 逐条打三条验收（不 import app 内部），写 evidence/acceptance.txt
tests/            101 个用例（真实 PostgreSQL 16）
evidence/         tests.txt（pytest 实跑）、http-demo.txt（真实 HTTP 主流程）、
                  acceptance.txt（三条验收的独立 HTTP 自检）、
                  acceptance-rerun.txt（同一个库上的第二次自检）、
                  commit-timing.txt（写请求提交时序：响应前已提交）
```

## 四、运行

命令块按 POSIX shell（Git Bash / WSL / Linux）书写；Windows PowerShell 把 `export NAME=...`
换成 `$env:NAME="..."`，其余不变。`python` 指项目 venv 的解释器（先 `source .venv/bin/activate`
或 `.\.venv\Scripts\Activate.ps1`）。

```bash
python -m pip install -r requirements.txt
# 1) 准备库（-U postgres 与下面 DSN 里的 postgres@ 对应；生产换成客户账号并加密码）
createdb -h 127.0.0.1 -p 5432 -U postgres refdb 2>/dev/null || true
export REF_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/refdb'
export REF_ID_ENCRYPTION_KEY="$(python -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
export REF_ID_FINGERPRINT_KEY="$(python -c 'import os;print(os.urandom(24).hex())')"
export REF_IAM_STUB_PATH=data/iam_stub.json
cp data/iam_stub.sample.json data/iam_stub.json
# 2) 建表
python -m alembic upgrade head
# 3) 起服务
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

空库第一次调用 `POST /api/admin/ref/reward-rules` 会发布 v1（后续版本必须严格 +1）。

## 五、测试（真实 PostgreSQL，不需要 Docker）

### 1) 单元/接口测试（只依赖 REF_TEST_DSN / REF_MIGRATION_DSN）

```bash
createdb -h 127.0.0.1 -p 5432 -U postgres ref2877_test 2>/dev/null || true
createdb -h 127.0.0.1 -p 5432 -U postgres ref2877_mig  2>/dev/null || true
export REF_TEST_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_test'
export REF_MIGRATION_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_mig'
python -m pytest                      # 101 passed（同库可重复跑）
python scripts/refresh_evidence.py    # 把本次输出写进 evidence/tests.txt
```

加密密钥与 IAM 桩由 `tests/conftest.py` 注入，所以这里只导两个 DSN；末行 warning 条数随
starlette/anyio 版本浮动（本机 2 条），不影响退出码。

### 2) 三条验收的 HTTP 自检（`14 PASS / 0 FAIL`，可在同一个库上重复跑）

`verify_acceptance.py` 起真实 uvicorn、用 httpx 发真实请求，**不 import app 内部**；它需要
运行期的全部配置，所以下面的块是自包含的（与上一块分开执行，`unset` 掉迁移 DSN）：

```bash
createdb -h 127.0.0.1 -p 5432 -U postgres ref2877_demo 2>/dev/null || true
unset REF_MIGRATION_DSN
export REF_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/ref2877_demo'
export REF_ID_ENCRYPTION_KEY="$(python -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
export REF_ID_FINGERPRINT_KEY="$(python -c 'import os;print(os.urandom(24).hex())')"
cp data/iam_stub.sample.json data/iam_stub.json
export REF_IAM_STUB_PATH=data/iam_stub.json
export REF_DEV_ECHO_SMS_CODE=1        # 仅本地：桩通道把验证码带回响应，生产不得开
python -m alembic upgrade head
python scripts/verify_acceptance.py   # 第 1 次：14 PASS / 0 FAIL（写 evidence/acceptance.txt）
python scripts/verify_acceptance.py   # 第 2 次：同一个库，仍 14 PASS / 0 FAIL（可另存为 acceptance-rerun.txt）
```

`verify_acceptance.py` 不要求库是空的：它先 `GET /api/ref/reward-rules/current` 读当前版本，
再发布「当前版本 + 1」，外部登记用每次随机的手机号。

### 3) 主流程冒烟（可选，要求「空库 + 仅一版规则」）

`demo_http.py` 按 v1/v2 写死演示顺序，重跑前重建库：

```bash
dropdb -h 127.0.0.1 -p 5432 -U postgres --if-exists ref2877_demo 2>/dev/null || true
createdb -h 127.0.0.1 -p 5432 -U postgres ref2877_demo
python -m alembic upgrade head
python scripts/demo_http.py           # 写 evidence/http-demo.txt
```

证据文件的生成时间/环境写在各自文件头与 `evidence/tests.txt` 里。

### 一步判定三条验收（给验收方）

```bash
python -m pytest -q \
  "tests/test_member_activation.py::test_staff_activate_forbidden_with_code" \
  "tests/test_external_registration.py::test_duplicate_phone_returns_409" \
  "tests/test_rule_version_gate.py::test_report_requires_reaccept_after_new_version" \
  "tests/test_rule_version_gate.py::test_external_report_also_gated_by_rule_version" \
  "tests/test_oracle_and_mutation.py::test_acceptance_comparison_turns_red_when_expectation_mutated"
# 期望：5 passed，退出码 0；任何一条断言被改坏，这条命令会红（非 0 退出）
```

### 验收方怎么拿登录态与规则版本（桩说明）

身份、短信都是桩：`data/iam_stub.sample.json`（`cp` 成 `data/iam_stub.json` 后生效）里是 6 个虚构 token，
`Authorization: Bearer <token>` 直接用，不需要真实 IAM：

| token | 角色 | 用途 |
| --- | --- | --- |
| `tok-member-1001` / `tok-member-1002` | `member`（已认证会员） | 会员开通、`GET /me`、报备 |
| `tok-staff-2001` | `staff`（客户员工） | **验收 1 的主体**；人工核验、发布规则 |
| `tok-sales-3001` | `sales`（招商业务员） | 验收 1 的另一主体（同样 403） |
| `tok-admin-9001` | `admin`（平台管理员） | 发布规则版本、核验、取结算候选 |
| `tok-account-4001` | `member` 但无 `member_id` | 未认证账号 → 403 `MEMBER_REQUIRED` |

奖励规则版本只能经接口发布（本单不含规则管理端）：空库第一次 `POST /api/admin/ref/reward-rules` 是 v1，
之后每次严格 +1；验收 3 就是「发 v2 → 未重新同意 → 报备 409 → 重新同意 → 报备 201」这条链。

`tests/test_oracle_and_mutation.py` 是可复算性层：证件号校验位与手机号归一化的**标准答案在测试文件内独立重算**（不与 `app/validators.py` 共用常量），
用固定种子随机生成 300 组证件号（每组 10 个错误校验位，共 3,000 次反例）与 200 组手机号写法逐组比对，
并显式证明「把期望值改一个字，比对会抛 AssertionError」——避免出现只证明断言写了、没证明断言有效的自证。

测试库不依赖既有数据：每个用例前 `TRUNCATE` 5 张表并种入 v1 规则；
迁移用例在独立库里 `alembic upgrade head` → 与 ORM 元数据比对表/列/索引 → `downgrade base`。

覆盖重点：员工与招商账号 403、重复手机号 409、发新版后报备 409、重新同意后放行、
未核验外部报备奖励暂缓且不在结算候选、核验只影响之后的报备、核验幂等与审计事件、
证件号密文可解且非明文、短信码过期与复用、错误契约、迁移与模型一致。

按文件清点（101 个用例，与 `evidence/tests.txt` 的 `collected` 行对得上）：

| 文件 | 用例数 | 覆盖 |
| --- | --- | --- |
| `tests/test_member_activation.py` | 14 | 开通、角色拦截（staff/sales/admin）、错误优先级、幂等、GET me 三态 |
| `tests/test_external_registration.py` | 19 | 登记、手机号查重（含原样重放与错码）、写法归一化、证件加密、短信码全分支 |
| `tests/test_rule_version_gate.py` | 9 | 发版、重同意、会员/外部两路报备门禁 |
| `tests/test_reports.py` | 13 | 报备、奖励暂缓、结算候选、令牌轮换 |
| `tests/test_staff_verification.py` | 9 | 人工核验、幂等、角色限制、404/422 |
| `tests/test_crypto_and_validation.py` | 20 | AES-GCM、指纹、掩码、手机号/证件号校验、配置闸门（含参数化） |
| `tests/test_errors_contract.py` | 7 | 错误信封、401/404/422、字段禁增 |
| `tests/test_migrations.py` | 5 | 迁移建表、列/索引比对、部分唯一索引生效、downgrade |
| `tests/test_oracle_and_mutation.py` | 5 | 独立标准答案复算、任意输入、比对会红 |
| 合计 | 101 | 数字取自 `pytest --collect-only -q`（与 `evidence/tests.txt` 的 `collected 101 items` 一致） |

「报备」与「结算批次」的边界：本单的 `/api/ref/referrers/*/reports` 只负责**收报备并按当时核验状态给出
`reward_status` / `settlement_eligible` 快照**，以及 `/api/admin/ref/settlement/eligible` 这个**取数口**；
奖励金额计算、结算批次生成与打款不在本单（见「不含项」）。

## 六、对外依赖与替换点

| 依赖 | 现状 | 对接方式 |
| --- | --- | --- |
| S2-IAM 登录态 | 桩：`data/iam_stub.json`，Bearer token → `member_id/display_name/roles` | 实现 `app.iam.IdentityProvider.resolve`（校验 JWT、取 roles），`deps.current_actor` 不变 |
| 短信通道 | 桩：进程内 TTL + 尝试次数，不下发真实短信 | 实现 `app.sms.SmsGateway.send`（阿里云/腾讯云国内节点），验证码存 Redis |
| 报备令牌 | `secrets.token_urlsafe(32)`，只存 SHA-256 | 无需替换；如需短信重发令牌再加一次性校验 |

`REF_DEV_ECHO_SMS_CODE=1` 只给本地联调/演示用（桩把验证码带回响应）；生产不得设置。

### 桩替换生产：配置映射与回滚

| 项 | 桩（本单） | 生产 | 回滚 |
| --- | --- | --- | --- |
| 身份 | `REF_IAM_STUB_PATH` 指向 JSON | 实现 `IdentityProvider.resolve` 校验 S2-IAM 的 JWT，读 `member_id/display_name/roles` | 把 `REF_IAM_STUB_PATH` 指回桩文件，代码不需要改 |
| 短信 | 进程内 `StubSmsGateway` | 实现 `SmsGateway.send` 调阿里云/腾讯云国内节点，`verify` 读 Redis 中的验证码 | 环境变量切回 stub 实现，错误码与接口签名不变 |
| 密钥 | 测试专用 base64url 32 字节 | 客户 KMS 注入 `REF_ID_ENCRYPTION_KEY` / `REF_ID_FINGERPRINT_KEY` | 轮换加密密钥需重加密 `id_number_ciphertext` 列；指纹密钥轮换需重算指纹，两步都写成运维脚本 |
| 令牌 | `report_token` 长期有效，`rotate-token` 轮换 | 同左 | 轮换后旧令牌立即 401，转介绍人需向运营重新领取 |

## 七、实现约定与已知边界

以下是本单自定的实现约定，不属于三条验收口径，验收时按 `error.code` 判定而不是按状态码：

| 约定 | 取值 | 理由 |
| --- | --- | --- |
| 手机号重复 | 409 `PHONE_ALREADY_REGISTERED` | 与 409 `RULE_REACCEPT_REQUIRED` 同状态码，靠 code 区分 |
| 待重同意 | 409 `RULE_REACCEPT_REQUIRED` | 原文未指定状态码，409 表示「当前状态不允许」 |
| 短信验证码 | TTL 300 秒、单次有效、5 次错误作废 | 与常见境内服务商默认策略对齐，可由环境变量调 TTL |
| 手机号判重与验证码的先后 | **先判重，再验码** | 见下方说明 |
| 写操作的提交时机 | **服务函数返回前 `session.commit()`** | FastAPI 的 yield 依赖收尾在响应发出之后，靠它提交会让「重同意 → 立刻报备」偶发 409；显式提交保证读己之写（`evidence/commit-timing.txt`） |
| 开通接口的错误优先级 | **角色先于请求体** | 员工/招商账号漏传 `agree` 或传 `agree=false` 仍返回 403 `STAFF_NOT_ELIGIBLE`；若 `agree` 不是布尔值，属于请求体格式错误，由框架在进入处理函数前返回 422（与角色无关） |
| 报备令牌 | 长期有效、可多次报备、可轮换 | 外部个人没有账号，定期过期会把报备路堵死 |
| 核验前的报备 | `reward_status=deferred` 且不进结算候选 | 快照语义：核验只影响之后的报备，补发走运营复核 |
| 会员实名 | 由 IAM 认证，`real_name_verified=true` | 会员本来就过了实名认证，不再重复人工核验 |

**为什么先判重再验码**：验收 2 的口径是「同一手机号第二次登记返回 409」。如果先验码，
把首次登记的请求原样重放（验证码已被消费）会先撞 400 `SMS_CODE_NOT_SENT`，
结果就取决于调用方有没有重新取码 —— 同一份验收在不同调用方式下结论不同，这是不该有的不确定性。
所以号码已登记时无条件返回 409；新号码仍必须先通过短信验证（`test_duplicate_phone_wins_over_invalid_code`、
`test_replayed_code_still_returns_duplicate_409`、`test_sms_code_single_use_at_gateway` 三条用例把两侧都钉住）。

代价要如实说：未持码的人可以对任意外部手机号 `POST /api/ref/referrers/external` 一次，
靠 409/其他错误码的差别探测该号码**是否已登记**；响应里没有任何已有转介绍人的字段（姓名、证件、令牌都拿不到），
只泄露一个布尔值。缓解：短信发送口与登记口按来源 IP / 号码做频率限制（由短信网关与 API 网关负责，不在本单实现），
或改成「先验码、重复时再回 409」并在验收口径里允许先取码 —— 两种都能消除该泄露，本单按验收口径选了前者。

## 八、数据与安全

- 证件号：AES-256-GCM（12 字节随机 nonce，AAD 固定），密文存 `bytea`，接口只回 `id_number_masked`；
  查重用独立密钥的 HMAC-SHA256 指纹，不可反推明文。
- 密钥只从环境变量读；缺失或长度非法直接启动失败，不静默降级。
- 表结构统一含 `id/org_id/site_id/created_at/created_by/updated_at/deleted_at`；软删除。
- 同意记录每次留一行（`source` 区分 activate / reaccept / external_register），可回溯「他签的是哪一版」。
- 报备写入时快照 `rule_version`，事后改规则不影响历史判定。
