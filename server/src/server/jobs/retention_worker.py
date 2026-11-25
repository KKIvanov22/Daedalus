"""Durable conversation erasure; Redis only wakes periodic PostgreSQL sweeps."""
import asyncio
import json
import logging
import os
import signal
import time

from redis import Redis

from server.database import SessionLocal
from server.assistant.conversation_retention import RetentionStore
from server.assistant.retention_policy import RetentionSettings, WAKE_QUEUE
from server.assistant.catalog_submissions import expire_submissions
from server.assistant.proposal_store import expire_previews
from server.assistant.proposal_source_cleanup import expire_model_sources
from server.assistant.proposal_authorization import expire_approvals

logger = logging.getLogger(__name__)
HEARTBEAT_KEY = "pcb:assistant:retention:heartbeat"


async def serve():
    policy = RetentionSettings.from_environment()
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)
    redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"), socket_connect_timeout=2, socket_timeout=3)
    next_sweep, last_success = 0, None
    counts = {}

    def sweep():
        with SessionLocal() as db:
            result=RetentionStore(db, policy).process_batch()
            result["catalog_submissions_expired"]=expire_submissions(db,policy.cleanup_batch)
            if result["catalog_submissions_expired"]>=policy.cleanup_batch:result["pending"]+=1
            previews=expire_previews(db,policy.cleanup_batch)
            result["proposal_bodies_expired"],result["proposal_receipts_expired"]=previews["bodies"],previews["receipts"]
            if max(previews.values())>=policy.cleanup_batch:result["pending"]+=1
            sources=expire_model_sources(db,policy.cleanup_batch)
            result["model_draft_sources_scanned"],result["model_draft_sources_erased"]=sources["scanned"],sources["erased"]
            if sources["scanned"]>=policy.cleanup_batch:result["pending"]+=1
            approvals=expire_approvals(db,policy.cleanup_batch)
            result["approvals_expired"],result["approval_receipts_expired"],result["edit_audit_events_expired"]=approvals["closed"],approvals["receipts"],approvals["events"]
            if max(approvals.values())>=policy.cleanup_batch:result["pending"]+=1
            return result

    try:
        while not stopped.is_set():
            try:
                if time.monotonic() >= next_sweep:
                    counts = await asyncio.to_thread(sweep)
                    last_success = time.time()
                    next_sweep = time.monotonic() + (1 if counts["pending"] else policy.interval_seconds)
                try:
                    await asyncio.to_thread(redis.set, HEARTBEAT_KEY, json.dumps({"updated_at": time.time(), "last_successful_sweep": last_success, "counts": counts}), ex=max(60, policy.interval_seconds*3))
                    wake = await asyncio.to_thread(redis.brpop, WAKE_QUEUE, 1)
                    if wake:
                        next_sweep = 0
                except Exception:
                    try:
                        await asyncio.wait_for(stopped.wait(), 1)
                    except TimeoutError:
                        pass
            except Exception as error:
                logger.error("Conversation retention sweep failed exception=%s", type(error).__name__)
                try:
                    await asyncio.wait_for(stopped.wait(), 1)
                except TimeoutError:
                    pass
    finally:
        redis.close()


def run():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())


if __name__ == "__main__":
    run()
