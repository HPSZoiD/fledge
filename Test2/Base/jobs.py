"""
Job Queue System - Persistence Layer
SQLite-based storage with atomic operations for concurrent access.
Each thread creates its own connection to avoid SQLite's threading restrictions.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

DB_PATH = "jobs.db"


class Job:
    """Represents a job in the queue."""
    
    def __init__(self, id: int, payload: str, status: str,
                 attempts: int, max_attempts: int, next_retry_at: Optional[float],
                 created_at: float, last_error: Optional[str]):
        self.id = id
        self.payload = payload
        self.status = status
        self.attempts = attempts
        self.max_attempts = max_attempts
        self.next_retry_at = next_retry_at
        self.created_at = created_at
        self.last_error = last_error
    
    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'payload': self.payload,
            'status': self.status,
            'attempts': self.attempts,
            'max_attempts': self.max_attempts,
            'next_retry_at': self.next_retry_at,
            'created_at': self.created_at,
            'last_error': self.last_error
        }
    
    @classmethod
    def from_row(cls, row: tuple) -> 'Job':
        return cls(
            id=row[0],
            payload=row[1],
            status=row[2],
            attempts=row[3],
            max_attempts=row[4],
            next_retry_at=row[5],
            created_at=row[6],
            last_error=row[7]
        )


@dataclass
class JobRepository:
    """Thread-safe repository for job operations.
    Each thread creates its own connection to avoid SQLite's threading restrictions.
    """
    
    def _get_connection(self) -> sqlite3.Connection:
        """Create a new connection per operation in each thread."""
        return sqlite3.connect(DB_PATH, check_same_thread=False)
    
    def init_schema(self):
        """Initialize the database schema if needed."""
        conn = self._get_connection()
        try:
            with conn:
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
    
    def enqueue(self, payload: str, max_attempts: int = 3) -> int:
        """Insert a new pending job atomically. Returns the job id."""
        now = datetime.now().timestamp()
        with closing(self._get_connection()) as conn:
            cursor = conn.execute(
                "INSERT INTO jobs (payload, status, attempts, max_attempts, created_at) VALUES (?, 'pending', ?, ?, ?)",
                (payload, max_attempts, max_attempts, now)
            )
            return cursor.lastrowid
    
    def claim_job(self) -> Optional[Job]:
        """
        Atomically claim a pending job that is ready to run.
        Returns the Job if claimed successfully, None otherwise.
        Uses a SELECT ... FOR UPDATE pattern for atomicity.
        """
        now = datetime.now().timestamp()
        with closing(self._get_connection()) as conn:
            # Find and lock the first available job
            cursor = conn.execute(
                """
                SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error
                FROM jobs
                WHERE status = 'pending'
                  AND (next_retry_at IS NULL OR next_retry_at <= ?)
                ORDER BY id ASC
                LIMIT 1
                FOR UPDATE
                """,
                (now,)
            )
            row = cursor.fetchone()
        
        if row is None:
            return None
        
        # Update status to 'running' atomically after successful claim
        with closing(self._get_connection()) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'running' WHERE id = ?",
                (row[0],)
            )
        
        return Job.from_row(row)
    
    def update_job(self, job_id: int, **kwargs) -> None:
        """Update a running job's status and metadata."""
        with closing(self._get_connection()) as conn:
            for key, value in kwargs.items():
                if value is not None:
                    placeholder = f"{key}=?"
                    update_sql = f"UPDATE jobs SET {placeholder} WHERE id = ?"
                    conn.execute(update_sql, (value,) * (len(kwargs) + 1))
    
    def get_job(self, job_id: int) -> Optional[Job]:
        """Get a job by id."""
        with closing(self._get_connection()) as conn:
            cursor = conn.execute(
                "SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error FROM jobs WHERE id = ?",
                (job_id,)
            )
            row = cursor.fetchone()
        
        if row is None:
            return None
        
        return Job.from_row(row)
    
    def get_all_pending(self) -> list[Job]:
        """Get all pending jobs that are ready to run."""
        now = datetime.now().timestamp()
        with closing(self._get_connection()) as conn:
            cursor = conn.execute(
                """
                SELECT id, payload, status, attempts, max_attempts, next_retry_at, created_at, last_error
                FROM jobs
                WHERE status = 'pending'
                  AND (next_retry_at IS NULL OR next_retry_at <= ?)
                ORDER BY id ASC
                """,
                (now,)
            )
            rows = cursor.fetchall()
        
        return [Job.from_row(row) for row in rows]
    
    def close(self):
        """Close the database connection (no-op since connections are per-thread)."""
        pass
