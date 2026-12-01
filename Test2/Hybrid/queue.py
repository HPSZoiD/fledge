import threading
import time
from typing import Callable, List, Optional
from storage import (
    get_connection,
    init_db,
    enqueue as db_enqueue,
    claim_job,
    mark_done,
    mark_failed,
    mark_retry,
)

class WorkerPool:
    def __init__(self, num_workers: int, job_fn: Callable[[str], None], stop_event: threading.Event):
        self.num_workers = num_workers
        self.job_fn = job_fn
        self.stop_event = stop_event
        self.threads: List[threading.Thread] = []
        self._active_ids = set()
        self._active_lock = threading.Lock()
        self.double_claim_ids = set()
        self._double_lock = threading.Lock()

    def start(self) -> None:
        for _ in range(self.num_workers):
            t = threading.Thread(target=self._worker_loop, daemon=True)
            t.start()
            self.threads.append(t)

    def _worker_loop(self) -> None:
        conn = get_connection()
        try:
            while not self.stop_event.is_set():
                job = claim_job(conn)
                if job is None:
                    self.stop_event.wait(timeout=0.5)
                    continue

                # Check for double claim
                with self._active_lock:
                    if job["id"] in self._active_ids:
                        with self._double_lock:
                            self.double_claim_ids.add(job["id"])
                        # Do not process this job; it is already claimed by another worker.
                        # The other worker's claim is still valid, so we must not touch its status.
                        # We will simply abandon this claim (but the DB row is already marked running).
                        # To avoid leaving a 'running' job unprocessed, we could mark it retry?
                        # Better: we do NOT process it and leave it as running. However, to prevent
                        # it from staying running forever, we should reset it to pending immediately.
                        # We'll mark it for retry with zero backoff so another worker can pick it up.
                        # Actually, the correct handling: the DB already has status='running' for this job
                        # because claim_job already committed. The double claim means a bug in the atomic
                        # claim logic; this code path should never be reached. We'll just log and exit
                        # the loop iteration.
                        continue
                    self._active_ids.add(job["id"])

                try:
                    self.job_fn(job["payload"])
                    mark_done(conn, job["id"])
                except Exception as e:
                    if job["attempts"] >= job["max_attempts"]:
                        mark_failed(conn, job["id"], str(e))
                    else:
                        mark_retry(conn, job["id"], job["attempts"])
                finally:
                    with self._active_lock:
                        self._active_ids.discard(job["id"])
        finally:
            conn.close()

    def stop(self) -> None:
        self.stop_event.set()

    def join(self, timeout: Optional[float] = None) -> None:
        for t in self.threads:
            t.join(timeout=timeout)


def enqueue(payload: str, max_attempts: int = 3) -> int:
    conn = get_connection()
    try:
        return db_enqueue(conn, payload, max_attempts)
    finally:
        conn.close()


def start_workers(num_workers: int, job_fn: Callable[[str], None]) -> WorkerPool:
    stop_event = threading.Event()
    pool = WorkerPool(num_workers, job_fn, stop_event)
    pool.start()
    return pool


def get_job_status(job_id: int) -> dict:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error FROM jobs WHERE id = ?",
            (job_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Job {job_id} not found")
        return {
            "id": row[0],
            "payload": row[1],
            "status": row[2],
            "attempts": row[3],
            "max_attempts": row[4],
            "next_retry_at": row[5],
            "created_at": row[6],
            "last_error": row[7],
        }
    finally:
        conn.close()
