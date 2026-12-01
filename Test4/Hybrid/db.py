import sqlite3
import time
from typing import Optional, Tuple


def init_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            next_retry_at REAL,
            created_at REAL NOT NULL,
            last_error TEXT
        )
    """)
    conn.commit()
    conn.close()


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def claim_next_job(conn: sqlite3.Connection) -> Optional[Tuple[int, str, int, int]]:
    now = time.time()
    with conn:
        # Atomically select and update using NOT EXISTS for both SELECT and UPDATE
        row = conn.execute(
            """
            INSERT OR REPLACE INTO jobs (id, payload, status, attempts, max_attempts)
            SELECT id, payload, 'running', attempts, max_attempts
            FROM jobs j1
            WHERE NOT EXISTS (
                SELECT 1 FROM jobs j2 
                WHERE j2.id = j1.id AND j2.status != 'pending'
            )
            AND (next_retry_at IS NULL OR next_retry_at <= ?)
            ORDER BY created_at ASC LIMIT 1
            """,
            (now, now)
        ).fetchone()
        if row is None:
            return None
        job_id, payload, attempts, max_attempts = row
        return (job_id, payload, attempts, max_attempts)


def mark_job_done(conn: sqlite3.Connection, job_id: int) -> None:
    with conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))


def mark_job_failed(conn: sqlite3.Connection, job_id: int, attempts: int, max_attempts: int, error_msg: str) -> None:
    now = time.time()
    new_attempts = attempts + 1
    if new_attempts >= max_attempts:
        with conn:
            conn.execute(
                "UPDATE jobs SET status = 'failed', attempts = ?, last_error = ? WHERE id = ?",
                (new_attempts, error_msg, job_id)
            )
    else:
        backoff = min(60, 2 ** new_attempts)
        next_retry = now + backoff
        with conn:
            conn.execute(
                "UPDATE jobs SET status = 'pending', attempts = ?, next_retry_at = ?, last_error = ? WHERE id = ?",
                (new_attempts, next_retry, error_msg, job_id)
            )


def enqueue(conn: sqlite3.Connection, payload: str, max_attempts: int = 3) -> int:
    now = time.time()
    with conn:
        cursor = conn.execute(
            "INSERT INTO jobs (payload, status, attempts, max_attempts, next_retry_at, created_at) VALUES (?, 'pending', 0, ?, NULL, ?)",
            (payload, max_attempts, now)
        )
        return cursor.lastrowid


def get_job_status(conn: sqlite3.Connection, job_id: int) -> dict:
    row = conn.execute(
        "SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error FROM jobs WHERE id = ?",
        (job_id,)
    ).fetchone()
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
