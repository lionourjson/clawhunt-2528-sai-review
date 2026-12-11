from fastapi import FastAPI

from .modules.sai.review_callback import router


def create_app(session_factory=None):
    app = FastAPI(title="SAI review integration")
    app.state.session_factory = session_factory
    app.include_router(router)
    return app


app = create_app()
