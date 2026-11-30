"""Separate durable solver worker; never runs inside an inference turn worker."""
import asyncio
import json
import logging
import os
import signal
import time

from redis import Redis

from server.database import SessionLocal
from server.assistant.analysis_artifacts import artifact_summary, encode_artifact
from server.assistant.analysis_config import AnalysisSettings
from server.assistant.analysis_store import WAKE_QUEUE
from server.assistant.analysis_worker_store import AnalysisWorkerStore
from server.assistant.spice_runner import SolverError, solve_generated, solver_identity

logger = logging.getLogger(__name__)
HEARTBEAT_KEY = "pcb:analysis:heartbeat"


async def serve():
    config = AnalysisSettings.from_environment()
    identity = solver_identity()
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopped.set)
    redis = Redis.from_url(os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"), socket_connect_timeout=2, socket_timeout=3)

    def call(method, *args, **kwargs):
        with SessionLocal() as db:
            return getattr(AnalysisWorkerStore(db, config), method)(*args, **kwargs)

    async def heartbeat():
        try:
            await asyncio.to_thread(redis.set, HEARTBEAT_KEY, json.dumps({"solver": identity, "schema": "analysis-artifact/1", "updated_at": time.time()}), ex=20)
        except Exception:
            pass  # Wake/health cache failure does not discard durable jobs.

    async def execute(claim):
        job_id, attempt = claim["job_id"], claim["attempt"]
        started = None

        async def perform():
            nonlocal started
            generated, request, limits, binding = await asyncio.to_thread(call, "inputs", job_id, attempt)
            started = time.monotonic()
            outcome = await solve_generated(generated, request, limits=limits)

            def prepare():
                summary = artifact_summary(outcome)
                payload, size, sha = encode_artifact(outcome, binding, max_bytes=config.artifact_max_bytes)
                return payload, size, sha, summary
            return await asyncio.to_thread(prepare)

        task = asyncio.create_task(perform())
        error = None
        diagnostic = None
        try:
            next_heartbeat = 0
            while not task.done():
                await asyncio.wait({task}, timeout=.5)
                if stopped.is_set():
                    raise SolverError("worker_stopped")
                if not task.done():
                    renew = time.monotonic() >= next_heartbeat
                    await asyncio.to_thread(call, "control", job_id, attempt, heartbeat=renew)
                    if renew:
                        await heartbeat()
                        next_heartbeat = time.monotonic()+3
            payload, size, sha, summary = await task
            elapsed = round((time.monotonic()-started)*1000) if started is not None else 0
            await asyncio.to_thread(call, "complete", job_id, attempt, payload=payload, uncompressed_bytes=size, sha256=sha, summary=summary, compute_ms=elapsed)
        except SolverError as cause:
            error = cause.code
            diagnostic = cause.diagnostic.model_dump(mode="json") if cause.diagnostic is not None else None
        except asyncio.CancelledError:
            error = "worker_stopped"
        except ValueError:
            error = "analysis_invalid_input_or_output"
        except Exception as cause:
            logger.exception("Analysis failed job_id=%s exception=%s", job_id, type(cause).__name__)
            error = "analysis_internal_error"
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if error:
                elapsed = round((time.monotonic()-started)*1000) if started is not None else 0
                await asyncio.to_thread(call, "fail", job_id, attempt, error, compute_ms=elapsed, diagnostic=diagnostic)

    try:
        while not stopped.is_set():
            try:
                await heartbeat()
                await asyncio.to_thread(call, "recover_expired")
                claim = await asyncio.to_thread(call, "claim", identity)
                if claim:
                    if not claim["cache_hit"]:
                        await execute(claim)
                    continue
                try:
                    await asyncio.to_thread(redis.brpop, WAKE_QUEUE, 2)
                except Exception:
                    try:
                        await asyncio.wait_for(stopped.wait(), 2)
                    except TimeoutError:
                        pass
            except Exception as cause:
                logger.exception("Analysis worker poll failed exception=%s", type(cause).__name__)
                try:
                    await asyncio.wait_for(stopped.wait(), 2)
                except TimeoutError:
                    pass
    finally:
        redis.close()


def run():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())


if __name__ == "__main__":
    run()
