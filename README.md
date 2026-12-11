# SAI review integration

Backend module for queuing fictional SAI task outputs for review and accepting signed decisions. It uses FastAPI, SQLAlchemy 2, Alembic, and PostgreSQL.

## Run

Use Python 3.11 or newer. Create the local PostgreSQL database, install dependencies, apply migrations, then run the API with an application-provided SQLAlchemy session factory. The database URL is configured in `alembic.ini`; production deployments should override it through deployment configuration. Set `SAI_REVIEW_WEBHOOK_SECRET` in the process environment.

```sh
python -m pip install -r requirements.txt
alembic upgrade head
pytest -v
```

Callback requests sign the exact raw JSON body using HMAC-SHA256 over `<unix timestamp>.<raw body>`. Send the timestamp in `X-Sai-Timestamp` and its lowercase hex digest in `X-Sai-Signature`. Timestamps more than 300 seconds from server time are rejected. The secret is read only from `SAI_REVIEW_WEBHOOK_SECRET`.

## S5-GW integration point

`ReviewQueueStub` is an in-process contract stub. Replace it with the configured S5-GW HTTP client, using `REVIEW_QUEUE_BASE_URL` from the deployment environment. The expected submit response contains `review_item_id`. Keep the task state update and queue call within the caller's transaction boundary; an external queue implementation should support an idempotency key to handle network retries. This repository does not implement the gateway service, review UI, CRM writeback, or file export.

`ensure_approved(db, task_id)` is the guard for both writeback and export callers. The caller must invoke it before performing either operation.

## Tests

Tests use the dedicated PostgreSQL database `clawhunt_2528_test` and truncate only its two SAI tables. Run the Alembic migration before pytest. The suite covers invalid and expired signatures, idempotent callback delivery, approval guards for writeback and export, and summary sanitization. Latest local run: 16 passed on Python 3.14.3 and PostgreSQL 16.10.
