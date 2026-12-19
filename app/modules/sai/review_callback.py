import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .callers import export_task_result, writeback_crm_result
from .db import create_session_factory
from .models import ReviewCallbackLog, SaiTask

router = APIRouter()
DECISIONS = {"approved": "approved", "rejected": "rejected", "returned_for_edit": "returned_for_edit"}


def get_session(request: Request):
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        session_factory = create_session_factory()
        request.app.state.session_factory = session_factory
    with session_factory() as db:
        yield db


@router.post("/api/sai/review-callbacks")
async def receive_callback(
    request: Request,
    db: Session = Depends(get_session),
    x_sai_timestamp: str | None = Header(default=None),
    x_sai_signature: str | None = Header(default=None),
):
    secret = os.getenv("SAI_REVIEW_WEBHOOK_SECRET", "")
    raw = await request.body()
    try:
        timestamp = int(x_sai_timestamp or "")
    except ValueError:
        raise HTTPException(401, "Invalid signature")
    if not secret or not x_sai_signature or abs(time.time() - timestamp) > 300:
        raise HTTPException(401, "Invalid signature")
    expected = hmac.new(secret.encode(), x_sai_timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_sai_signature):
        raise HTTPException(401, "Invalid signature")
    try:
        body = json.loads(raw)
        callback_id = str(body["callback_id"])
        task_id = uuid.UUID(body["task_id"])
        decision = DECISIONS[body["decision"]]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(422, "Invalid callback payload")
    task = db.scalar(select(SaiTask).where(SaiTask.id == task_id).with_for_update())
    if task is None or task.deleted_at is not None:
        raise HTTPException(404, "Task not found")
    existing = db.scalar(select(ReviewCallbackLog).where(ReviewCallbackLog.callback_id == callback_id))
    if existing:
        return {"status": "duplicate", "decision": task.status}
    try:
        with db.begin_nested():
            db.add(
                ReviewCallbackLog(
                    callback_id=callback_id,
                    task_id=task_id,
                    decision=decision,
                    org_id=task.org_id,
                    site_id=task.site_id,
                    created_by=task.created_by,
                )
            )
            task.status = decision
            task.decision = decision
            db.flush()
    except IntegrityError:
        return {"status": "duplicate", "decision": task.status}
    db.commit()
    return {"status": task.status}


@router.post("/api/sai/tasks/{task_id}/writeback")
def trigger_writeback(
    task_id: uuid.UUID,
    request: Request,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_session),
):
    return writeback_crm_result(
        db,
        task_id,
        crm_stub=request.app.state.crm_writeback_stub,
        payload=payload,
    )


@router.post("/api/sai/tasks/{task_id}/export")
def trigger_export(
    task_id: uuid.UUID,
    request: Request,
    payload: dict = Body(default_factory=dict),
    db: Session = Depends(get_session),
):
    fmt = str(payload.get("format", "xlsx"))
    return export_task_result(
        db,
        task_id,
        export_stub=request.app.state.result_export_stub,
        fmt=fmt,
    )
