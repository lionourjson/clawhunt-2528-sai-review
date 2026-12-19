"""写回 CRM 与导出文件两类调用方及对应接口桩，均强制经过 ensure_approved 门禁。"""
import uuid

from sqlalchemy.orm import Session

from .guards import ensure_approved


class CrmWritebackStub:
    """CRM 写回接口桩（对接 S2-CRM 写回接口）。"""

    def __init__(self):
        self.records: list[dict] = []

    def writeback(self, *, task_id: uuid.UUID, payload: dict) -> dict:
        record = {
            "writeback_id": str(uuid.uuid4()),
            "task_id": str(task_id),
            "payload": payload,
        }
        self.records.append(record)
        return record


class ResultExportStub:
    """结果导出接口桩（对接报表/文件导出服务）。"""

    def __init__(self):
        self.records: list[dict] = []

    def export(self, *, task_id: uuid.UUID, fmt: str = "xlsx") -> dict:
        record = {
            "export_id": str(uuid.uuid4()),
            "task_id": str(task_id),
            "format": fmt,
        }
        self.records.append(record)
        return record


def writeback_crm_result(
    db: Session,
    task_id: uuid.UUID,
    *,
    crm_stub: CrmWritebackStub,
    payload: dict,
) -> dict:
    """CRM 写回调用方：先通过 ensure_approved 门禁，再执行写回。"""
    task = ensure_approved(db, task_id)
    return crm_stub.writeback(task_id=task.id, payload=payload)


def export_task_result(
    db: Session,
    task_id: uuid.UUID,
    *,
    export_stub: ResultExportStub,
    fmt: str = "xlsx",
) -> dict:
    """文件导出调用方：先通过 ensure_approved 门禁，再执行导出。"""
    task = ensure_approved(db, task_id)
    return export_stub.export(task_id=task.id, fmt=fmt)
