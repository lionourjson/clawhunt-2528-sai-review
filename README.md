# SAI Review Integration

招商 AI（SAI）输出推送复核队列与复核结果回调模块，基于 FastAPI、SQLAlchemy 2、Alembic 与 PostgreSQL 16。

## 环境变量配置

所有数据库连接串、外部服务地址与签名密钥均**仅从环境变量读取**，代码与 `alembic.ini` 中不包含硬编码连接串或密钥；缺失必需环境变量时会立即抛出明确错误。

| 环境变量 | 必需 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 是 | PostgreSQL SQLAlchemy 连接串，例如 `postgresql+psycopg://<user>:<pass>@<host>:5432/<db>` |
| `SAI_REVIEW_WEBHOOK_SECRET` | 是 | 回调接口 HMAC-SHA256 签名密钥 |
| `REVIEW_QUEUE_BASE_URL` | 提交复核时必需 | S5-GW 复核队列服务基址，客户端向 `{REVIEW_QUEUE_BASE_URL}/api/review/items` 发送 `POST` 请求 |
| `REVIEW_QUEUE_TIMEOUT_SECONDS` | 否 | 复核队列 HTTP 请求超时时间（秒），默认 `10` |

## 安装、迁移与启动 API

需要 Python 3.11 及以上版本和 PostgreSQL 16。

```sh
python -m pip install -r requirements.txt

export DATABASE_URL="postgresql+psycopg://<user>@<host>:5432/<db>"
export SAI_REVIEW_WEBHOOK_SECRET="<your-webhook-secret>"
export REVIEW_QUEUE_BASE_URL="https://review-gateway.example.test"

# 1. 执行数据库迁移
alembic upgrade head

# 2. 启动回调与调用方 API 服务（应用启动时自动根据 DATABASE_URL 构建 SQLAlchemy 会话工厂）
uvicorn app.main:app --host 0.0.0.0 --port 8000

# 3. 运行测试套件
pytest -v
```

## 回调签名约定

回调接口为 `POST /api/sai/review-callbacks`，使用 HMAC-SHA256 对 `<unix_timestamp>.<raw_json_body>` 计算小写十六进制摘要：

- 请求头 `X-Sai-Timestamp`：Unix 秒级时间戳，距服务端当前时间超过 300 秒返回 `401`。
- 请求头 `X-Sai-Signature`：小写十六进制 HMAC-SHA256 摘要，校验失败或缺少密钥返回 `401` 且任务状态不变。
- 幂等性：按 `callback_id` 唯一约束去重，同一 `callback_id` 重复回调只记录一条审计日志、只更新一次任务状态。

## 对接点说明

### 1. S5-GW 复核队列（`POST /api/review/items`）

- **客户端**：`app/modules/sai/review_client.py` 中的 `ReviewQueueHttpClient` 与 `submit_for_review()`。
  - 从环境变量 `REVIEW_QUEUE_BASE_URL` 读取服务基址，通过 `httpx.Client` 发送真实 `POST {REVIEW_QUEUE_BASE_URL}/api/review/items` 请求。
  - 请求体固定包含 9 个字段：`source`、`task_id`、`output_version`、`item_type`、`review_level`、`assignee_role`、`title`、`summary`、`detail_url`。
  - 推送前由 `app/modules/sai/sanitizer.py` 对 `summary` 做手机号（支持连续 11 位、短横线/空格分隔及 `+86`/`0086`/`86` 前缀）与邮箱脱敏，并限制长度不超过 200 字。
  - 成功（HTTP 2xx 且返回 `review_item_id`）后将 `sai_tasks.status` 更新为 `in_review` 并持久化 `review_item_id`；若上游返回非 2xx 或响应缺失 `review_item_id`，抛出 `ReviewQueueClientError`，任务保持 `succeeded` 状态不变。
- **接口桩**：`app/modules/sai/stubs/review_queue_stub.py` 中的 `ReviewQueueStub`，实现了 `POST /api/review/items` 契约，支持以 FastAPI 路由（`create_router()`）或 `httpx.MockTransport`（`as_transport()`）方式运行。
- **切换真实接口**：将 `REVIEW_QUEUE_BASE_URL` 指向真实 S5-GW 服务地址，调用 `submit_for_review(db, task, ...)` 时不传入自定义 `transport` 即可直连真实网关。

### 2. 写回与导出调用方门禁（`ensure_approved`）

- **门禁函数**：`app/modules/sai/guards.py` 中的 `ensure_approved(db, task_id)`，未处于 `approved` 状态（含不存在或已软删除）时抛出 `HTTPException(409, detail="REVIEW_REQUIRED")`。
- **调用方与接口桩**：`app/modules/sai/callers.py` 提供两类调用方及对接桩：
  - CRM 写回：`writeback_crm_result()` / `POST /api/sai/tasks/{task_id}/writeback`（对接 `CrmWritebackStub`，切换 S2-CRM 时替换该桩）。
  - 文件导出：`export_task_result()` / `POST /api/sai/tasks/{task_id}/export`（对接 `ResultExportStub`，切换真实导出服务时替换该桩）。

## PostgreSQL 16 迁移与测试实测输出

以下为在独立 PostgreSQL 16 数据库上执行版本查询、`alembic upgrade head` 与 `pytest -v` 的原始输出（已移除本机绝对路径）：

```text
PostgreSQL 16.10, compiled by Visual C++ build 1944, 64-bit
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_sai_review, Create SAI task and review callback tables.

============================= test session starts =============================
platform win32 -- Python 3.14.3, pytest-8.4.0, pluggy-1.7.0
cachedir: .pytest_cache
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, asyncio-1.5.0
collected 29 items

tests/test_sai_review_flow.py::test_invalid_signature_or_timestamp_returns_401_without_state_change[bad_signature] PASSED [  3%]
tests/test_sai_review_flow.py::test_invalid_signature_or_timestamp_returns_401_without_state_change[expired] PASSED [  6%]
tests/test_sai_review_flow.py::test_invalid_signature_or_timestamp_returns_401_without_state_change[missing_signature] PASSED [ 10%]
tests/test_sai_review_flow.py::test_callback_id_three_retries_update_once_and_audit_once PASSED [ 13%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[writeback-succeeded] PASSED [ 17%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[writeback-in_review] PASSED [ 20%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[writeback-rejected] PASSED [ 24%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[writeback-returned_for_edit] PASSED [ 27%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[writeback-missing] PASSED [ 31%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[export-succeeded] PASSED [ 34%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[export-in_review] PASSED [ 37%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[export-rejected] PASSED [ 41%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[export-returned_for_edit] PASSED [ 44%]
tests/test_sai_review_flow.py::test_unapproved_task_blocked_for_writeback_and_export[export-missing] PASSED [ 48%]
tests/test_sai_review_flow.py::test_approved_task_allowed_for_writeback_and_export[writeback] PASSED [ 51%]
tests/test_sai_review_flow.py::test_approved_task_allowed_for_writeback_and_export[export] PASSED [ 55%]
tests/test_sai_review_flow.py::test_http_client_posts_to_review_items_with_all_nine_fields PASSED [ 58%]
tests/test_sai_review_flow.py::test_http_client_non_2xx_keeps_task_succeeded PASSED [ 62%]
tests/test_sai_review_flow.py::test_review_queue_stub_fastapi_route PASSED [ 65%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[13812345678] PASSED [ 68%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[138-1234-5678] PASSED [ 72%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[138 1234 5678] PASSED [ 75%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[+86 138 1234 5678] PASSED [ 79%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[+86-138-1234-5678] PASSED [ 82%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[0086 139 8765 4321] PASSED [ 86%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[fake.person@example.test] PASSED [ 89%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[Alice.Smith+vip@sub.corp-cn.example.co.uk] PASSED [ 93%]
tests/test_sai_review_flow.py::test_submission_sanitizes_phone_and_email_variants_in_queued_payload[BD_Team-01@partner.example.org] PASSED [ 96%]
tests/test_sai_review_flow.py::test_app_creates_session_factory_from_env_and_fails_when_missing PASSED [100%]

======================= 29 passed in 4.48s =======================
```
