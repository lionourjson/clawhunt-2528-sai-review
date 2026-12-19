"""复核队列 HTTP 提交客户端（POST {REVIEW_QUEUE_BASE_URL}/api/review/items）。"""
import os

import httpx
from sqlalchemy.orm import Session

from .models import SaiTask
from .sanitizer import contains_contact_data, sanitize_summary


class ReviewQueueClientError(RuntimeError):
    """复核队列 HTTP 接口调用失败时抛出的异常。"""

    def __init__(self, message: str, *, status_code: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


def get_review_queue_base_url() -> str:
    base_url = os.getenv("REVIEW_QUEUE_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError("REVIEW_QUEUE_BASE_URL environment variable is required")
    return base_url


def get_review_queue_timeout() -> float:
    raw = os.getenv("REVIEW_QUEUE_TIMEOUT_SECONDS", "10").strip()
    try:
        timeout = float(raw)
    except ValueError as exc:
        raise RuntimeError("REVIEW_QUEUE_TIMEOUT_SECONDS must be a number") from exc
    if timeout <= 0:
        raise RuntimeError("REVIEW_QUEUE_TIMEOUT_SECONDS must be positive")
    return timeout


class ReviewQueueHttpClient:
    """向 S5-GW 复核队列发送 POST {REVIEW_QUEUE_BASE_URL}/api/review/items 的 HTTP 客户端。"""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = (base_url or "").strip().rstrip("/") or get_review_queue_base_url()
        self.timeout = timeout if timeout is not None else get_review_queue_timeout()
        self.transport = transport

    def submit(self, payload: dict) -> dict:
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=self.timeout,
                transport=self.transport,
            ) as http_client:
                response = http_client.post("/api/review/items", json=payload)
        except httpx.HTTPError as exc:
            raise ReviewQueueClientError(f"Review queue request failed: {exc}") from exc

        if not (200 <= response.status_code < 300):
            raise ReviewQueueClientError(
                f"Review queue returned HTTP {response.status_code}",
                status_code=response.status_code,
                body=response.text,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ReviewQueueClientError(
                "Review queue returned invalid JSON",
                status_code=response.status_code,
                body=response.text,
            ) from exc

        review_item_id = data.get("review_item_id") if isinstance(data, dict) else None
        if not review_item_id:
            raise ReviewQueueClientError(
                "Review queue response missing review_item_id",
                status_code=response.status_code,
                body=response.text,
            )
        return data


def submit_for_review(
    db: Session,
    task: SaiTask,
    *,
    client: ReviewQueueHttpClient | None = None,
    item_type: str,
    review_level: str,
    assignee_role: str,
    title: str,
    summary: str,
    detail_url: str,
) -> dict:
    """校验并脱敏后通过 HTTP POST /api/review/items 提交复核，成功时更新任务为 in_review。"""
    if task.status != "succeeded":
        raise ValueError("Only succeeded tasks can be sent for review")
    safe_summary = sanitize_summary(summary)
    if len(safe_summary) > 200 or contains_contact_data(safe_summary):
        raise ValueError("Unsafe review summary")
    payload = {
        "source": "sai",
        "task_id": str(task.id),
        "output_version": task.output_version,
        "item_type": item_type,
        "review_level": review_level,
        "assignee_role": assignee_role,
        "title": title,
        "summary": safe_summary,
        "detail_url": detail_url,
    }
    queue_client = client or ReviewQueueHttpClient()
    result = queue_client.submit(payload)
    task.status = "in_review"
    task.review_item_id = str(result["review_item_id"])
    db.flush()
    return result
