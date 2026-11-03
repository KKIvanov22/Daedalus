from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.exceptions import RedisError
import uvicorn

from server.admin import register_admin
from server.api.router import api_router
from server.api.editor_body_limit import EditorBodyLimitMiddleware
from server.api.dependency_errors import redis_unavailable
from server.services.redis_client import check_redis_connection, close_redis_connection

@asynccontextmanager
async def lifespan(_: FastAPI):
    check_redis_connection()
    yield
    close_redis_connection()


app = FastAPI(lifespan=lifespan)
app.add_exception_handler(RedisError, redis_unavailable)
app.add_middleware(EditorBodyLimitMiddleware)
admin = register_admin(app)
app.include_router(api_router)

@app.get("/")
def root():
    return {"message": "Hello from server"}


@app.get("/healthz")
def healthz():
    check_redis_connection()
    return {"status": "ok"}


def run() -> None:
    uvicorn.run("server.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    run()
