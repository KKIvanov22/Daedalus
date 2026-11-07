"""One isolated PDF parse at a time; SQL owns authority, Redis wakes polling."""
import asyncio
import json
import logging
import os
import signal
import time

from redis import Redis

from server.database import SessionLocal
from server.assistant.document_parse import parse_document
from server.assistant.document_parse_models import parser_digest
from server.assistant.document_sources import DocumentError
from server.assistant.parse_job_config import ParseJobSettings, WAKE_QUEUE
from server.assistant.parse_job_store import ParseJobStore
from server.assistant.parse_pdf_read import read_saved_pdf

logger = logging.getLogger(__name__)
HEARTBEAT_KEY = "pcb:document-parses:heartbeat"


async def serve():
    config = ParseJobSettings.from_environment()
    stopped = asyncio.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(signum, stopped.set)
    redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"), socket_connect_timeout=2, socket_timeout=3)
    last_poll = None

    def call(method, *args):
        with SessionLocal() as db:
            return getattr(ParseJobStore(db, config), method)(*args)

    async def heartbeat():
        while not stopped.is_set():
            try:
                await asyncio.to_thread(redis.set, HEARTBEAT_KEY, json.dumps({"updated_at": time.time(), "last_database_poll": last_poll, "parser_sha256": parser_digest()}), ex=30)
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
                raise DocumentError("parse_worker_stopped")
            if time.monotonic()-checked >= 1:
                await asyncio.to_thread(call, "control", job["parse_id"], job["attempt"])
                checked = time.monotonic()

        try:
            snapshot = await asyncio.to_thread(call, "input_snapshot", job["parse_id"], job["attempt"])
            body = await read_saved_pdf(snapshot, seconds=job["read_seconds"], check=check)
            snapshot = None
            result = await parse_document(body, limits=job["limits"], selection=job["selection"], check=check)
            await asyncio.to_thread(call, "complete", job["parse_id"], job["attempt"], result, body)
        except DocumentError as error:
            await asyncio.to_thread(call, "fail", job["parse_id"], job["attempt"], error.code)
        except Exception as error:
            logger.error("Parse attempt failed exception=%s", type(error).__name__)
            await asyncio.to_thread(call, "fail", job["parse_id"], job["attempt"], "parse_worker_failed")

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
                logger.error("Parse worker poll failed exception=%s", type(error).__name__)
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
