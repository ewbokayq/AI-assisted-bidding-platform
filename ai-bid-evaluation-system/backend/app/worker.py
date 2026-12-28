"""Optional standalone deployment: python -m app.worker."""
import signal
import threading

from app.utils.secret_redaction import install_secret_log_redaction

install_secret_log_redaction()

from app.core.config import settings
from app.core.migrations import run_startup_migrations
from app.services.evaluation_worker_pool import evaluation_worker_pool


def main():
    settings.ensure_runtime_dirs()
    run_startup_migrations()
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    evaluation_worker_pool.start()
    try:
        done.wait()
    finally:
        evaluation_worker_pool.stop()


if __name__ == "__main__":
    main()
