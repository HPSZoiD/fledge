"""
Job Queue System - Worker Pool
Threaded workers with atomic job claiming and exponential backoff.
"""

import threading
import time
from typing import Callable, Optional

from jobs import Job, JobRepository


class WorkerPool:
    """
    A pool of worker threads that pull pending jobs atomically,
    execute them, and update status with exponential backoff on failure.
    
    Features:
    - Atomic job claiming (no two workers claim the same job)
    - Exponential backoff with 60-second max cap
    - Graceful shutdown without dropping in-progress work
    """
    
    def __init__(self, num_workers: int = 4, job_fn: Optional[Callable[[str], None]] = None):
        self.num_workers = num_workers
        self.job_fn = job_fn
        self.repo = JobRepository()
        self._stop_event = threading.Event()
        self._workers: list[threading.Thread] = []
        self._claimed_ids_lock = threading.Lock()
        self._currently_claimed_ids: set[int] = set()
    
    def _worker_loop(self, worker_id: int):
        """
        Main loop for a single worker thread.
        Uses a short sleep between polls to avoid busy-waiting.
        """
        while not self._stop_event.is_set():
            try:
                # Atomically claim a pending job
                job = self.repo.claim_job()
                
                if job is None:
                    # No work available - sleep briefly before polling again
                    time.sleep(0.1)
                    continue
                
                # Track that we're claiming this job
                with self._claimed_ids_lock:
                    self._currently_claimed_ids.add(job.id)
                
                try:
                    # Execute the job function
                    self.job_fn(job.payload)
                    
                    # Success - mark as done
                    self.repo.update_job(
                        job.id,
                        status='done'
                    )
                    
                except Exception as e:
                    # Failure - handle with exponential backoff
                    attempts = job.attempts + 1
                    max_attempts = job.max_attempts
                    
                    if attempts < max_attempts:
                        # Retry with exponential backoff, capped at 60 seconds
                        backoff_seconds = min(2 ** attempts, 60)
                        next_retry_at = time.time() + backoff_seconds
                        self.repo.update_job(
                            job.id,
                            status='pending',
                            attempts=attempts,
                            next_retry_at=next_retry_at,
                            last_error=str(e)
                        )
                    else:
                        # Max attempts reached - mark as failed
                        self.repo.update_job(
                            job.id,
                            status='failed',
                            attempts=attempts,
                            last_error=str(e)
                        )
                
                finally:
                    # Release the claim
                    with self._claimed_ids_lock:
                        self._currently_claimed_ids.discard(job.id)
            
            except Exception as e:
                # Worker thread error - log and continue
                print(f"Worker {worker_id} error: {e}")
    
    def start(self):
        """
        Start all worker threads.
        Returns self for method chaining.
        """
        if not self.job_fn:
            raise ValueError("No job function provided. Call start_workers() with a job_fn.")
        
        # Create and start worker threads
        for i in range(self.num_workers):
            t = threading.Thread(target=self._worker_loop, args=(i,), daemon=False)
            self._workers.append(t)
            t.start()
        
        return self
    
    def stop(self) -> None:
        """
        Gracefully shutdown all workers.
        Sets the stop event to signal workers to finish current job and exit.
        """
        self._stop_event.set()
    
    def join(self) -> None:
        """
        Block until all workers have finished their work.
        """
        for t in self._workers:
            t.join()
    
    @property
    def stop_event(self) -> threading.Event:
        """Return the stop event for external control."""
        return self._stop_event
