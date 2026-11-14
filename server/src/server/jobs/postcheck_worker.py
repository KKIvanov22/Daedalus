"""Bounded deterministic post-commit checks, independently of inference."""
import asyncio
import json
import logging
import os
import signal
import time

from redis import Redis

from server.database import SessionLocal
from server.assistant.proposal_postchecks import CheckFailure, PostCheckSettings, claim, finish, run_child

HEARTBEAT_KEY="pcb:assistant:postcheck:heartbeat"
logger=logging.getLogger(__name__)


def process_one(policy):
    with SessionLocal() as db:task=claim(db,policy)
    if task is None:return False
    if task.get("terminalized"):return True
    result,failure=None,None
    try:result=run_child(task,policy)
    except CheckFailure as error:failure=error
    except Exception:failure=CheckFailure("evaluation_failed")
    with SessionLocal() as db:finish(db,task,policy,result=result,failure=failure)
    return True


async def serve():
    policy=PostCheckSettings.from_environment()
    stopped=asyncio.Event()
    loop=asyncio.get_running_loop()
    for signum in (signal.SIGINT,signal.SIGTERM):loop.add_signal_handler(signum,stopped.set)
    redis=Redis.from_url(os.environ.get("REDIS_URL","redis://127.0.0.1:6379/0"),socket_connect_timeout=2,socket_timeout=3)
    last_success=None
    try:
        while not stopped.is_set():
            worked=False
            try:
                worked=await asyncio.to_thread(process_one,policy)
                last_success=time.time()
            except Exception as error:logger.error("Post-check work failed exception=%s",type(error).__name__)
            try:
                await asyncio.to_thread(redis.set,HEARTBEAT_KEY,json.dumps({"updated_at":time.time(),"last_successful_poll":last_success}),ex=max(120,policy.timeout_seconds+60))
            except Exception:pass
            if not worked:
                try:await asyncio.wait_for(stopped.wait(),policy.poll_seconds)
                except TimeoutError:pass
    finally:redis.close()


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())
