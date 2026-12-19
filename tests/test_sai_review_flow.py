import hashlib
import hmac
import json
import os
import re
import time
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.main import create_app
from app.modules.sai.callers import (
    CrmWritebackStub,
    ResultExportStub,
    export_task_result,
    writeback_crm_result,
)
from app.modules.sai.db import create_session_factory, get_database_url
from app.modules.sai.models import ReviewCallbackLog, SaiTask
from app.modules.sai.review_client import (
    ReviewQueueClientError,
    ReviewQueueHttpClient,
    get_review_queue_base_url,
    submit_for_review,
)
from app.modules.sai.sanitizer import contains_contact_data
from app.modules.sai.stubs.review_queue_stub import REQUIRED_REVIEW_ITEM_FIELDS, ReviewQueueStub

DATABASE_URL = get_database_url()
alembic_config = Config("alembic.ini")
command.upgrade(alembic_config, "head")
engine = create_engine(DATABASE_URL)
Session = sessionmaker(engine, expire_on_commit=False)

required_tables = {"sai_tasks", "sai_review_callback_logs"}
missing_tables = required_tables - set(inspect(engine).get_table_names())
if missing_tables:
    raise RuntimeError(f"Alembic migration did not create required tables: {sorted(missing_tables)}")

INDEPENDENT_PHONE_RE = re.compile(r"(?<!\d)(?:(?:\+|00)?86[\s\-]*)?1[3-9](?:[\s\-]?\d){9}(?!\d)")
INDEPENDENT_EMAIL_RE = re.compile(r"(?i)[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@pytest.fixture(autouse=True)
def clean_database():
    with engine.begin() as connection:
        connection.exec_driver_sql("TRUNCATE sai_review_callback_logs, sai_tasks CASCADE")
    yield


@pytest.fixture
def client(monkeypatch):
    secret = "unit-test-secret"
    monkeypatch.setenv("SAI_REVIEW_WEBHOOK_SECRET", secret)
    crm_stub = CrmWritebackStub()
    export_stub = ResultExportStub()
    review_stub = ReviewQueueStub()
    app = create_app(
        Session,
        crm_writeback_stub=crm_stub,
        result_export_stub=export_stub,
        review_queue_stub=review_stub,
    )
    return TestClient(app), secret, crm_stub, export_stub, review_stub


def new_task(status="succeeded"):
    task = SaiTask(org_id=uuid.uuid4(), site_id=uuid.uuid4(), created_by=uuid.uuid4(), status=status)
    with Session.begin() as db:
        db.add(task)
    return task.id


def signed(api_client, secret, body, timestamp=None, signature_override=None):
    raw = json.dumps(body, separators=(",", ":")).encode()
    timestamp = str(timestamp or int(time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    headers = {"X-Sai-Timestamp": timestamp, "X-Sai-Signature": signature_override or signature}
    return api_client.post("/api/sai/review-callbacks", content=raw, headers=headers)


def callback_body(task_id, callback_id="cb-1", decision="approved"):
    return {"callback_id": callback_id, "task_id": str(task_id), "decision": decision}


@pytest.mark.parametrize("failure", ["bad_signature", "expired", "missing_signature"])
def test_invalid_signature_or_timestamp_returns_401_without_state_change(client, failure):
    api, secret, *_ = client
    task_id = new_task()
    body = callback_body(task_id)
    if failure == "bad_signature":
        response = signed(api, secret, body, signature_override="0" * 64)
    elif failure == "expired":
        response = signed(api, secret, body, timestamp=int(time.time()) - 301)
    else:
        response = api.post(
            "/api/sai/review-callbacks",
            json=body,
            headers={"X-Sai-Timestamp": str(int(time.time()))},
        )
    assert response.status_code == 401
    with Session() as db:
        assert db.get(SaiTask, task_id).status == "succeeded"


def test_callback_id_three_retries_update_once_and_audit_once(client):
    api, secret, *_ = client
    task_id = new_task()
    body = callback_body(task_id)
    responses = [signed(api, secret, body) for _ in range(3)]
    assert [response.status_code for response in responses] == [200, 200, 200]
    with Session() as db:
        assert db.get(SaiTask, task_id).status == "approved"
        assert db.scalar(select(func.count()).select_from(ReviewCallbackLog)) == 1


@pytest.mark.parametrize("status", ["succeeded", "in_review", "rejected", "returned_for_edit", "missing"])
@pytest.mark.parametrize("caller", ["writeback", "export"])
def test_unapproved_task_blocked_for_writeback_and_export(client, status, caller):
    api, _, crm_stub, export_stub, _ = client
    task_id = uuid.uuid4() if status == "missing" else new_task(status)

    # 1. 服务函数调用方校验
    local_crm_stub = CrmWritebackStub()
    local_export_stub = ResultExportStub()
    with Session() as db, pytest.raises(HTTPException) as error:
        if caller == "writeback":
            writeback_crm_result(db, task_id, crm_stub=local_crm_stub, payload={"company": "示例企业"})
        else:
            export_task_result(db, task_id, export_stub=local_export_stub, fmt="xlsx")
    assert error.value.status_code == 409
    assert error.value.detail == "REVIEW_REQUIRED"
    assert local_crm_stub.records == []
    assert local_export_stub.records == []

    # 2. HTTP 桩接口调用方校验
    if caller == "writeback":
        response = api.post(f"/api/sai/tasks/{task_id}/writeback", json={"company": "示例企业"})
        assert response.status_code == 409
        assert response.json()["detail"] == "REVIEW_REQUIRED"
        assert crm_stub.records == []
    else:
        response = api.post(f"/api/sai/tasks/{task_id}/export", json={"format": "pdf"})
        assert response.status_code == 409
        assert response.json()["detail"] == "REVIEW_REQUIRED"
        assert export_stub.records == []


@pytest.mark.parametrize("caller", ["writeback", "export"])
def test_approved_task_allowed_for_writeback_and_export(client, caller):
    api, _, crm_stub, export_stub, _ = client
    task_id = new_task("approved")

    local_crm_stub = CrmWritebackStub()
    local_export_stub = ResultExportStub()
    with Session() as db:
        if caller == "writeback":
            svc_res = writeback_crm_result(db, task_id, crm_stub=local_crm_stub, payload={"industry": "制造"})
            assert svc_res["task_id"] == str(task_id)
            assert len(local_crm_stub.records) == 1
        else:
            svc_res = export_task_result(db, task_id, export_stub=local_export_stub, fmt="xlsx")
            assert svc_res["task_id"] == str(task_id)
            assert len(local_export_stub.records) == 1

    if caller == "writeback":
        response = api.post(f"/api/sai/tasks/{task_id}/writeback", json={"industry": "制造"})
        assert response.status_code == 200
        assert response.json()["task_id"] == str(task_id)
        assert len(crm_stub.records) == 1
    else:
        response = api.post(f"/api/sai/tasks/{task_id}/export", json={"format": "pdf"})
        assert response.status_code == 200
        assert response.json()["task_id"] == str(task_id)
        assert response.json()["format"] == "pdf"
        assert len(export_stub.records) == 1


def test_http_client_posts_to_review_items_with_all_nine_fields(monkeypatch):
    monkeypatch.setenv("REVIEW_QUEUE_BASE_URL", "https://review-gateway.example.test")
    stub = ReviewQueueStub()
    http_client = ReviewQueueHttpClient(transport=stub.as_transport())
    task_id = new_task()

    with Session.begin() as db:
        task = db.get(SaiTask, task_id)
        result = submit_for_review(
            db,
            task,
            client=http_client,
            item_type="lead_enrich",
            review_level="L1",
            assignee_role="sales_lead",
            title="虚构企业补全复核",
            summary="已完成公开信息补全，请复核。",
            detail_url="/workbench/sai/tasks/1",
        )
        assert task.status == "in_review"
        assert task.review_item_id == result["review_item_id"]

    assert len(stub.requests) == 1
    recorded = stub.requests[0]
    assert recorded["method"] == "POST"
    assert recorded["path"] == "/api/review/items"
    assert recorded["url"] == "https://review-gateway.example.test/api/review/items"
    assert set(recorded["payload"].keys()) == set(REQUIRED_REVIEW_ITEM_FIELDS)
    assert recorded["payload"]["source"] == "sai"
    assert recorded["payload"]["task_id"] == str(task_id)
    assert recorded["payload"]["output_version"] == 1
    assert recorded["payload"]["item_type"] == "lead_enrich"
    assert recorded["payload"]["review_level"] == "L1"
    assert recorded["payload"]["assignee_role"] == "sales_lead"
    assert recorded["payload"]["title"] == "虚构企业补全复核"
    assert recorded["payload"]["detail_url"] == "/workbench/sai/tasks/1"


def test_http_client_non_2xx_keeps_task_succeeded(monkeypatch):
    monkeypatch.setenv("REVIEW_QUEUE_BASE_URL", "https://review-gateway.example.test")
    failing_stub = ReviewQueueStub(fail_status=502, fail_detail="Bad Gateway")
    http_client = ReviewQueueHttpClient(transport=failing_stub.as_transport())
    task_id = new_task("succeeded")

    with pytest.raises(ReviewQueueClientError) as exc_info:
        with Session.begin() as db:
            task = db.get(SaiTask, task_id)
            submit_for_review(
                db,
                task,
                client=http_client,
                item_type="lead_enrich",
                review_level="L1",
                assignee_role="sales_lead",
                title="上游故障测试",
                summary="复核摘要内容",
                detail_url="/workbench/sai/tasks/2",
            )
    assert exc_info.value.status_code == 502
    assert len(failing_stub.requests) == 1
    assert failing_stub.requests[0]["method"] == "POST"
    assert failing_stub.requests[0]["path"] == "/api/review/items"

    with Session() as db:
        reloaded = db.get(SaiTask, task_id)
        assert reloaded.status == "succeeded"
        assert reloaded.review_item_id is None


def test_review_queue_stub_fastapi_route(client):
    api, _, _, _, review_stub = client
    payload = {
        "source": "sai",
        "task_id": str(uuid.uuid4()),
        "output_version": 1,
        "item_type": "quote",
        "review_level": "L2",
        "assignee_role": "sales_director",
        "title": "报价复核",
        "summary": "示例摘要",
        "detail_url": "/workbench/sai/quotes/1",
    }
    response = api.post("/api/review/items", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["review_item_id"]
    assert len(review_stub.items) == 1


@pytest.mark.parametrize(
    "raw_contact",
    [
        "13812345678",
        "138-1234-5678",
        "138 1234 5678",
        "+86 138 1234 5678",
        "+86-138-1234-5678",
        "0086 139 8765 4321",
        "fake.person@example.test",
        "Alice.Smith+vip@sub.corp-cn.example.co.uk",
        "BD_Team-01@partner.example.org",
    ],
)
def test_submission_sanitizes_phone_and_email_variants_in_queued_payload(monkeypatch, raw_contact):
    monkeypatch.setenv("REVIEW_QUEUE_BASE_URL", "https://review-gateway.example.test")
    stub = ReviewQueueStub()
    http_client = ReviewQueueHttpClient(transport=stub.as_transport())
    task_id = new_task()

    raw_summary = f"请联系 {raw_contact} 确认方案，" + "测" * 240
    with Session.begin() as db:
        task = db.get(SaiTask, task_id)
        result = submit_for_review(
            db,
            task,
            client=http_client,
            item_type="lead_enrich",
            review_level="L1",
            assignee_role="reviewer",
            title="脱敏验证任务",
            summary=raw_summary,
            detail_url="/review/item",
        )
        assert task.status == "in_review"
        assert task.review_item_id == result["review_item_id"]

    assert len(stub.items) == 1
    pushed_summary = stub.items[0]["summary"]
    assert len(pushed_summary) <= 200
    assert raw_contact not in pushed_summary
    assert not contains_contact_data(pushed_summary)
    assert INDEPENDENT_PHONE_RE.search(pushed_summary) is None
    assert INDEPENDENT_EMAIL_RE.search(pushed_summary) is None


def test_app_creates_session_factory_from_env_and_fails_when_missing(monkeypatch):
    # 验证缺失环境变量时明确报错
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        get_database_url()
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_session_factory()

    monkeypatch.delenv("REVIEW_QUEUE_BASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="REVIEW_QUEUE_BASE_URL"):
        get_review_queue_base_url()

    # 恢复 DATABASE_URL，验证不传 session_factory 的默认 create_app() 能正常启动并处理回调
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    secret = "env-session-secret"
    monkeypatch.setenv("SAI_REVIEW_WEBHOOK_SECRET", secret)
    task_id = new_task()
    env_app = create_app()
    with TestClient(env_app) as env_client:
        response = signed(env_client, secret, callback_body(task_id, callback_id="cb-env-1", decision="approved"))
        assert response.status_code == 200
        assert response.json() == {"status": "approved"}
    with Session() as db:
        assert db.get(SaiTask, task_id).status == "approved"
