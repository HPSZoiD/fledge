"""
Job Queue System - Public API
High-level interface for job submission and status queries.
"""

from typing import Callable, Optional

from jobs import JobRepository
from worker import WorkerPool


class JobQueue:
    """
    Public API for the job queue system.
    
    Provides:
    - enqueue(payload, max_attempts) -> int: Insert a new pending job
    - start_workers(num_workers, job_fn) -> WorkerPool: Start worker pool
    - get_job_status(job_id) -> dict: Get current status of a job
    """
    
    def __init__(self):
        self.repo = JobRepository()
        self.repo.init_schema()
    
    def enqueue(self, payload: str, max_attempts: int = 3) -> int:
        """
        Insert a new pending job.
        
        Args:
            payload: The data to process
            max_attempts: Maximum number of retry attempts (default: 3)
        
        Returns:
            The unique id of the created job
        """
        return self.repo.enqueue(payload, max_attempts)
    
    def start_workers(self, num_workers: int = 4, job_fn: Optional[Callable[[str], None]] = None) -> WorkerPool:
        """
        Start a pool of worker threads.
        
        Args:
            num_workers: Number of worker threads (default: 4)
            job_fn: Function to execute on each job payload
        
        Returns:
            A WorkerPool handle with .stop() and .join() methods
        """
        pool = WorkerPool(num_workers=num_workers, job_fn=job_fn)
        return pool.start()
    
    def get_job_status(self, job_id: int) -> dict:
        """
        Get the current status of a job.
        
        Args:
            job_id: The unique id of the job
        
        Returns:
            A dictionary with all job fields as keys and values
        """
        job = self.repo.get_job(job_id)
        if job is None:
            return {'error': 'Job not found'}
        return job.to_dict()
    
    def close(self) -> None:
        """Close the database connection."""
        self.repo.close()
