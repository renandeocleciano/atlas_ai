"""Worker entry point: ``python -m investigation_worker``.

Polls the PostgreSQL job queue and runs one investigation at a time. Run several processes for
parallelism; ``SKIP LOCKED`` keeps them from colliding. SIGTERM finishes the current job first.
"""

from __future__ import annotations

import os
import signal
import socket
import threading
from types import FrameType

from atlas.bootstrap import Container
from atlas.shared.config import get_settings
from atlas.shared.observability import configure_logging, configure_tracing, get_logger
from investigation_worker.runner import run_job

log = get_logger("investigation_worker")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    configure_tracing(f"{settings.otel_service_name}-worker", settings.otel_exporter_otlp_endpoint)
    container = Container(settings)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    stop = threading.Event()

    def shutdown(signum: int, _: FrameType | None) -> None:
        log.info("worker_shutdown_requested", signal=signum)
        stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    log.info("worker_started", worker_id=worker_id, mode=settings.mode.value)
    while not stop.is_set():
        job = container.queue.claim(worker_id)
        if job is None:
            stop.wait(settings.worker_poll_seconds)
            continue
        log.info(
            "job_claimed",
            job_id=job.job_id,
            investigation_id=job.investigation_id,
            attempt=job.attempt,
        )
        status = run_job(container, job, worker_id)
        log.info("job_finished", job_id=job.job_id, status=status.value)


if __name__ == "__main__":
    main()
