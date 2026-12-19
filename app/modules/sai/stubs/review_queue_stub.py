"""S5-GW 复核队列 HTTP 接口桩（POST /api/review/items）。"""
import json
import uuid

import httpx
from fastapi import APIRouter, HTTPException

REQUIRED_REVIEW_ITEM_FIELDS = (
    "source",
    "task_id",
    "output_version",
    "item_type",
    "review_level",
    "assignee_role",
    "title",
    "summary",
    "detail_url",
)


class ReviewQueueStub:
    """实现 POST /api/review/items 契约的 S5-GW 复核队列接口桩。

    可作为 FastAPI 路由挂载，或通过 as_transport() 供 ReviewQueueHttpClient
    发起真实 HTTP POST /api/review/items 请求（测试与联调使用）。
    """

    def __init__(self, *, fail_status: int | None = None, fail_detail: str = "Upstream review queue error"):
        self.items: list[dict] = []
        self.requests: list[dict] = []
        self.fail_status = fail_status
        self.fail_detail = fail_detail

    def handle_post_item(self, *, method: str, path: str, url: str, payload: dict) -> tuple[int, dict]:
        self.requests.append(
            {
                "method": method,
                "path": path,
                "url": url,
                "payload": payload,
            }
        )
        if self.fail_status is not None:
            return self.fail_status, {"detail": self.fail_detail}

        missing = [field for field in REQUIRED_REVIEW_ITEM_FIELDS if field not in payload]
        if missing:
            return 422, {"detail": f"Missing required fields: {', '.join(missing)}"}

        item = {**payload, "review_item_id": str(uuid.uuid4())}
        self.items.append(item)
        return 201, item

    def create_router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/api/review/items", status_code=201)
        async def create_review_item(payload: dict):
            status_code, body = self.handle_post_item(
                method="POST",
                path="/api/review/items",
                url="/api/review/items",
                payload=payload,
            )
            if status_code >= 400:
                raise HTTPException(status_code=status_code, detail=body.get("detail", "Stub error"))
            return body

        return router

    def as_transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method != "POST" or request.url.path != "/api/review/items":
                return httpx.Response(
                    status_code=404,
                    json={"detail": f"Unexpected {request.method} {request.url.path}"},
                )
            try:
                payload = json.loads(request.content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return httpx.Response(status_code=400, json={"detail": "Invalid JSON body"})
            status_code, body = self.handle_post_item(
                method=request.method,
                path=request.url.path,
                url=str(request.url),
                payload=payload,
            )
            return httpx.Response(status_code=status_code, json=body)

        return httpx.MockTransport(handler)
