from fastapi import HTTPException
from sqlalchemy.orm import Session

from .models import SaiTask


def ensure_approved(db: Session, task_id) -> SaiTask:
    task = db.get(SaiTask, task_id)
    if task is None or task.deleted_at is not None or task.status != "approved":
        raise HTTPException(status_code=409, detail="REVIEW_REQUIRED")
    return task
