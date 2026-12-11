import uuid


class ReviewQueueStub:
    """In-process S5-GW contract stub; replace with the configured gateway client."""

    def __init__(self):
        self.items: list[dict] = []

    def submit(self, payload: dict) -> dict:
        item = {**payload, "review_item_id": str(uuid.uuid4())}
        self.items.append(item)
        return item
