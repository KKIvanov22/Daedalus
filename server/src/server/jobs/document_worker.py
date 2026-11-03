"""Single bounded retrieval per controller; PostgreSQL owns the lifecycle."""
import asyncio
import json
import logging
import os
import signal
import time

from redis import Redis

from server.database import SessionLocal
from server.assistant.document_config import DocumentSettings, WAKE_QUEUE, configured_sources
from server.assistant.document_fetch import fetch_document
from server.assistant.document_sources import DocumentError, fetcher_digest
from server.assistant.document_store import DocumentStore

logger = logging.getLogger(__name__)
HEARTBEAT_KEY = "pcb:documents:heartbeat"


async def serve():
    config, sources = DocumentSettings.from_environment(), configured_sources()
    stopped = asyncio.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(signum, stopped.set)
    redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"), socket_connect_timeout=2, socket_timeout=3)
    last_poll = None

    def call(method, *args):
        with SessionLocal() as db:
            return getattr(DocumentStore(db, config, sources), method)(*args)

    async def heartbeat():
        while not stopped.is_set():
            try:
                await asyncio.to_thread(redis.set, HEARTBEAT_KEY, json.dumps({"updated_at": time.time(), "last_database_poll": last_poll, "sources": {key: source.digest() for key, source in sources.items()}, "fetcher_sha256": fetcher_digest()}), ex=30)
            except Exception:
                pass
            try:
                await asyncio.wait_for(stopped.wait(), 5)
            except TimeoutError:
                pass

    async def execute(job):
        checked = 0

        async def check():
            nonlocal checked
            if stopped.is_set():
                raise DocumentError("document_worker_stopped")
            if time.monotonic()-checked >= 1:
                await asyncio.to_thread(call, "control", job["document_id"], job["attempt"])
                checked = time.monotonic()

        try:
            result = await fetch_document(job["source"], job["url"], limits=job["limits"], check=check)
            await asyncio.to_thread(call, "complete", job["document_id"], job["attempt"], result)
        except DocumentError as error:
            await asyncio.to_thread(call, "fail", job["document_id"], job["attempt"], error.code)
        except Exception as error:
            logger.error("Document attempt failed exception=%s", type(error).__name__)
            await asyncio.to_thread(call, "fail", job["document_id"], job["attempt"], "document_worker_failed")

    health = asyncio.create_task(heartbeat())
    try:
        while not stopped.is_set():
            try:
                await asyncio.to_thread(call, "recover_expired")
                job = await asyncio.to_thread(call, "claim")
                last_poll = time.time()
                if job is not None:
                    await execute(job)
                    continue
                try:
                    await asyncio.to_thread(redis.brpop, WAKE_QUEUE, 1)
                except Exception:
                    await asyncio.sleep(1)
            except Exception as error:
                logger.error("Document worker poll failed exception=%s", type(error).__name__)
                try:
                    await asyncio.wait_for(stopped.wait(), 1)
                except TimeoutError:
                    pass
    finally:
        stopped.set()
        await health
        redis.close()


def run():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())


if __name__ == "__main__":
    run()
