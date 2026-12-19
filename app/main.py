from contextlib import asynccontextmanager

from fastapi import FastAPI

from .modules.sai.callers import CrmWritebackStub, ResultExportStub
from .modules.sai.db import create_session_factory
from .modules.sai.review_callback import router
from .modules.sai.stubs.review_queue_stub import ReviewQueueStub


def create_app(
    session_factory=None,
    *,
    crm_writeback_stub: CrmWritebackStub | None = None,
    result_export_stub: ResultExportStub | None = None,
    review_queue_stub: ReviewQueueStub | None = None,
):
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if application.state.session_factory is None:
            application.state.session_factory = create_session_factory()
        yield

    application = FastAPI(title="SAI review integration", lifespan=lifespan)
    application.state.session_factory = session_factory
    application.state.crm_writeback_stub = crm_writeback_stub or CrmWritebackStub()
    application.state.result_export_stub = result_export_stub or ResultExportStub()
    application.include_router(router)
    if review_queue_stub is not None:
        application.state.review_queue_stub = review_queue_stub
        application.include_router(review_queue_stub.create_router())
    return application


app = create_app()
