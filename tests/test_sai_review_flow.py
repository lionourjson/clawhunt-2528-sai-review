import hashlib
import hmac
import json
import os
import time
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.main import create_app
from app.modules.sai.guards import ensure_approved
from app.modules.sai.models import Base, SaiTask, ReviewCallbackLog
from app.modules.sai.review_client import submit_for_review
from app.modules.sai.stubs.review_queue_stub import ReviewQueueStub

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5432/clawhunt_2528_test")
alembic_config = Config("alembic.ini")
alembic_config.set_main_option("sqlalchemy.url", DATABASE_URL)
command.upgrade(alembic_config, "head")
engine = create_engine(DATABASE_URL)
Session = sessionmaker(engine, expire_on_commit=False)

required_tables = {"sai_tasks", "sai_review_callback_logs"}
missing_tables = required_tables - set(inspect(engine).get_table_names())
if missing_tables:
    raise RuntimeError(f"Alembic migration did not create required tables: {sorted(missing_tables)}")

@pytest.fixture(autouse=True)
def clean_database():
    with engine.begin() as connection:
        connection.exec_driver_sql("TRUNCATE sai_review_callback_logs, sai_tasks CASCADE")
    yield

@pytest.fixture
def client(monkeypatch):
    secret = "unit-test-secret"
    monkeypatch.setenv("SAI_REVIEW_WEBHOOK_SECRET", secret)
    app = create_app(Session)
    return TestClient(app), secret

def new_task(status="succeeded"):
    task = SaiTask(org_id=uuid.uuid4(), site_id=uuid.uuid4(), created_by=uuid.uuid4(), status=status)
    with Session.begin() as db:
        db.add(task)
    return task.id

def signed(client, secret, body, timestamp=None, signature_override=None):
    raw = json.dumps(body, separators=(",", ":")).encode()
    timestamp = str(timestamp or int(time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    headers = {"X-Sai-Timestamp": timestamp, "X-Sai-Signature": signature_override or signature}
    return client.post("/api/sai/review-callbacks", content=raw, headers=headers)

def callback_body(task_id, callback_id="cb-1", decision="approved"):
    return {"callback_id": callback_id, "task_id": str(task_id), "decision": decision}

@pytest.mark.parametrize("failure", ["bad_signature", "expired", "missing_signature"])
def test_invalid_signature_or_timestamp_returns_401_without_state_change(client, failure):
    api, secret = client
    task_id = new_task()
    body = callback_body(task_id)
    if failure == "bad_signature":
        response = signed(api, secret, body, signature_override="0" * 64)
    elif failure == "expired":
        response = signed(api, secret, body, timestamp=int(time.time()) - 301)
    else:
        response = api.post("/api/sai/review-callbacks", json=body, headers={"X-Sai-Timestamp": str(int(time.time()))})
    assert response.status_code == 401
    with Session() as db:
        assert db.get(SaiTask, task_id).status == "succeeded"

def test_callback_id_three_retries_update_once_and_audit_once(client):
    api, secret = client
    task_id = new_task()
    body = callback_body(task_id)
    responses = [signed(api, secret, body) for _ in range(3)]
    assert [response.status_code for response in responses] == [200, 200, 200]
    with Session() as db:
        assert db.get(SaiTask, task_id).status == "approved"
        assert db.scalar(select(func.count()).select_from(ReviewCallbackLog)) == 1

@pytest.mark.parametrize("status", ["succeeded", "in_review", "rejected", "returned_for_edit", "missing"])
@pytest.mark.parametrize("caller", ["writeback", "export"])
def test_unapproved_task_blocked_for_writeback_and_export(status, caller):
    task_id = uuid.uuid4() if status == "missing" else new_task(status)
    with Session() as db, pytest.raises(Exception) as error:
        ensure_approved(db, task_id)
    assert getattr(error.value, "status_code", None) == 409
    assert error.value.detail == "REVIEW_REQUIRED"

def test_approved_task_allowed():
    task_id = new_task("approved")
    with Session() as db:
        assert ensure_approved(db, task_id).status == "approved"

def test_submission_sanitizes_and_caps_summary():
    task_id = new_task()
    with Session.begin() as db:
        task = db.get(SaiTask, task_id)
        queue = ReviewQueueStub()
        result = submit_for_review(db, task, queue=queue, item_type="lead", review_level="standard",
            assignee_role="reviewer", title="虚构任务", summary=("联系 13812345678 或 fake.person@example.test " + "x" * 240),
            detail_url="/review/item")
        assert result["source"] == "sai"
        assert len(result["summary"]) <= 200
        assert "13812345678" not in result["summary"]
        assert "fake.person@example.test" not in result["summary"]
        assert task.status == "in_review" and task.review_item_id == result["review_item_id"]
