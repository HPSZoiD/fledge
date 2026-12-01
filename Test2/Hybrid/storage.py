import sqlite3
import time
from typing import Optional, Dict, Any

DB_PATH = "jobs.db"

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn

def init_db() -> None:
    conn = get_connection()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payload TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','done','failed')),
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                next_retry_at REAL,
                created_at REAL NOT NULL DEFAULT (strftime('%s','now')),
                last_error TEXT
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, next_retry_at);")
        conn.commit()
    finally:
        conn.close()

def enqueue(conn: sqlite3.Connection, payload: str, max_attempts: int = 3) -> int:
    cursor = conn.execute(
        "INSERT INTO jobs (payload, max_attempts, created_at) VALUES (?, ?, ?)",
        (payload, max_attempts, time.time())
    )
    conn.commit()
    return cursor.lastrowid

def claim_job(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        now = time.time()
        cursor = conn.execute(
            """UPDATE jobs SET status = 'running', attempts = attempts + 1
            WHERE id = (
                SELECT id FROM jobs
                WHERE status = 'pending' AND (next_retry_at IS NULL OR next_retry_at <= ?)
                ORDER BY id LIMIT 1
            ) AND status = 'pending'
            RETURNING id, payload, attempts, max_attempts""",
            (now,)
        )
        row = cursor.fetchone()
        if row:
            job = {
                "id": row[0],
                "payload": row[1],
                "attempts": row[2],
                "max_attempts": row[3]
            }
            conn.commit()
            return job
        else:
            conn.commit()
            return None
    except Exception:
        conn.rollback()
        raise

def mark_done(conn: sqlite3.Connection, job_id: int) -> None:
    conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
    conn.commit()

def mark_failed(conn: sqlite3.Connection, job_id: int, error_msg: str) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'failed', last_error = ? WHERE id = ?",
        (error_msg, job_id)
    )
    conn.commit()

def mark_retry(conn: sqlite3.Connection, job_id: int, attempts: int) -> None:
    backoff = min(2 ** attempts, 60)
    next_retry = time.time() + backoff
    conn.execute(
        "UPDATE jobs SET status = 'pending', next_retry_at = ? WHERE id = ?",
        (next_retry, job_id)
    )
    conn.commit()
