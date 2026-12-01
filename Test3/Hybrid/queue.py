import sqlite3
import threading
import time
from typing import Callable, Optional, Dict, Any, Set

DB_PATH = 'jobs.db'

def _init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS jobs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "payload TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'pending', "
        "attempts INTEGER NOT NULL DEFAULT 0, "
        "max_attempts INTEGER NOT NULL DEFAULT 3, "
        "next_retry_at REAL, "
        "created_at REAL NOT NULL, "
        "last_error TEXT"
        ")"
    )
    conn.commit()
    conn.close()

_init_db()

def _claim_job(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = time.time()
        cur = conn.execute(
            "SELECT id, payload, attempts, max_attempts FROM jobs "
            "WHERE status = 'pending' AND (next_retry_at IS NULL OR next_retry_at <= ?) "
            "ORDER BY id LIMIT 1",
            (now,)
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return None
        job_id = row[0]
        conn.execute("UPDATE jobs SET status = 'running' WHERE id = ?", (job_id,))
        conn.commit()
        return {"id": row[0], "payload": row[1], "attempts": row[2], "max_attempts": row[3]}
    except Exception:
        conn.rollback()
        raise

def enqueue(payload: str, max_attempts: int = 3) -> int:
    conn = sqlite3.connect(DB_PATH)
    conn.isolation_level = None
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO jobs (payload, status, attempts, max_attempts, next_retry_at, created_at, last_error) "
                "VALUES (?, 'pending', 0, ?, NULL, ?, NULL)",
                (payload, max_attempts, time.time())
            )
            return cur.lastrowid
    finally:
        conn.close()

def get_job_status(job_id: int) -> dict:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.execute(
            "SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error "
            "FROM jobs WHERE id = ?",
            (job_id,)
        )
        row = cur.fetchone()
        if row is None:
            return {}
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

class WorkerPool:
    def __init__(self, num_workers: int, job_fn: Callable[[str], None], claim_set: Optional[Set[int]] = None):
        self.num_workers = num_workers
        self.job_fn = job_fn
        self.claim_set = claim_set
        self.stop_event = threading.Event()
        self.threads = []

    def start(self) -> 'WorkerPool':
        for _ in range(self.num_workers):
            t = threading.Thread(target=self._worker)
            t.daemon = True  # allow clean exit even if join is not called
            t.start()
            self.threads.append(t)
        return self

    def stop(self) -> None:
        self.stop_event.set()

    def join(self, timeout: Optional[float] = None) -> None:
        for t in self.threads:
            t.join(timeout)

    def _worker(self) -> None:
        conn = sqlite3.connect(DB_PATH)
        conn.isolation_level = None  # manual transaction control
        try:
            while not self.stop_event.is_set():
                job = _claim_job(conn)
                if job is None:
                    time.sleep(0.5)
                    continue
                job_id = job["id"]
                payload = job["payload"]
                attempts = job["attempts"]
                max_attempts = job["max_attempts"]

                # double-claim detection (test harness support)
                if self.claim_set is not None:
                    if job_id in self.claim_set:
                        # Mark as failed with error and don't process further
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute(
                            "UPDATE jobs SET status = 'failed', last_error = ? WHERE id = ?",
                            ("Double claim detected", job_id)
                        )
                        conn.commit()
                        raise RuntimeError(f"Double claim detected for job {job_id}")
                    self.claim_set.add(job_id)

                try:
                    self.job_fn(payload)
                    # success
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "UPDATE jobs SET status = 'done', last_error = NULL WHERE id = ?",
                        (job_id,)
                    )
                    conn.commit()
                except Exception as e:
                    error_msg = str(e)
                    attempts += 1
                    if attempts < max_attempts:
                        backoff = min(2 ** attempts, 60)
                        next_retry = time.time() + backoff
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute(
                            "UPDATE jobs SET status = 'pending', attempts = ?, next_retry_at = ?, last_error = ? WHERE id = ?",
                            (attempts, next_retry, error_msg, job_id)
                        )
                        conn.commit()
                    else:
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute(
                            "UPDATE jobs SET status = 'failed', attempts = ?, last_error = ? WHERE id = ?",
                            (attempts, error_msg, job_id)
                        )
                        conn.commit()
                finally:
                    if self.claim_set is not None:
                        self.claim_set.discard(job_id)
        finally:
            conn.close()

def start_workers(num_workers: int, job_fn: Callable[[str], None], claim_set: Optional[Set[int]] = None) -> WorkerPool:
    pool = WorkerPool(num_workers, job_fn, claim_set)
    pool.start()
    return pool
