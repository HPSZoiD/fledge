import db
import threading
import time
from typing import Callable, Optional

DB_PATH = "jobs.db"


def init_db() -> None:
    db.init_db(DB_PATH)


class WorkerPool:
    def __init__(self, threads: list[threading.Thread], stop_event: threading.Event):
        self.threads = threads
        self.stop_event = stop_event

    def stop(self) -> None:
        self.stop_event.set()

    def join(self) -> None:
        for t in self.threads:
            t.join()


def start_workers(num_workers: int, job_fn: Callable[[str], None], claim_fn: Optional[Callable] = None) -> WorkerPool:
    if claim_fn is None:
        claim_fn = db.claim_next_job
    
    db.init_db(DB_PATH)
    threads: list[threading.Thread] = []
    stop_event = threading.Event()
    
    for _ in range(num_workers):
        t = threading.Thread(
            target=_worker,
            args=(db.connect, stop_event, job_fn, claim_fn),
            daemon=True
        )
        threads.append(t)
        t.start()
    
    return WorkerPool(threads, stop_event)


def _worker(conn_factory, stop_event, job_fn, claim_fn):
    conn = conn_factory(DB_PATH)
    try:
        while not stop_event.is_set():
            job = claim_fn(conn)
            if job is None:
                # No job ready, sleep up to 1 second but wake early if stopped
                stop_event.wait(1)
                continue
            job_id, payload, attempts, max_attempts = job
            try:
                job_fn(payload)
            except Exception as e:
                db.mark_job_failed(conn, job_id, attempts, max_attempts, str(e))
            else:
                db.mark_job_done(conn, job_id)
    finally:
        conn.close()


def enqueue(payload: str, max_attempts: int = 3) -> int:
    conn = db.connect(DB_PATH)
    try:
        return db.enqueue(conn, payload, max_attempts)
    finally:
        conn.close()


def get_job_status(job_id: int) -> dict:
    conn = db.connect(DB_PATH)
    try:
        return db.get_job_status(conn, job_id)
    finally:
        conn.close()
