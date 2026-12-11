from sqlalchemy.orm import Session

from .models import SaiTask
from .sanitizer import sanitize_summary, contains_contact_data


def submit_for_review(db: Session, task: SaiTask, *, queue, item_type: str,
                      review_level: str, assignee_role: str, title: str,
                      summary: str, detail_url: str) -> dict:
    if task.status != "succeeded":
        raise ValueError("Only succeeded tasks can be sent for review")
    safe_summary = sanitize_summary(summary)
    if len(safe_summary) > 200 or contains_contact_data(safe_summary):
        raise ValueError("Unsafe review summary")
    payload = {
        "source": "sai", "task_id": str(task.id),
        "output_version": task.output_version, "item_type": item_type,
        "review_level": review_level, "assignee_role": assignee_role,
        "title": title, "summary": safe_summary, "detail_url": detail_url,
    }
    result = queue.submit(payload)
    task.status = "in_review"
    task.review_item_id = result["review_item_id"]
    db.flush()
    return result
