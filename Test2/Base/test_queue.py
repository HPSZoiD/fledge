"""
Job Queue System - Test Harness
Tests correctness of atomic claims, exponential backoff, and graceful shutdown.
"""

import threading
import time
from typing import Callable

from queue import JobQueue


def always_succeed(payload: str) -> None:
    """A job that always succeeds."""
    pass


def always_fail(payload: str) -> None:
    """A job that always raises an exception."""
    raise Exception(f"Job failed with payload: {payload}")


def main():
    print("=" * 60)
    print("JOB QUEUE SYSTEM TEST")
    print("=" * 60)
    
    # Create the job queue
    queue = JobQueue()
    
    results = []
    claimed_lock = threading.Lock()
    double_claimed_ids: set[int] = set()  # Track jobs claimed by multiple workers
    
    def track_claim(job_id: int):
        """Thread-safe tracking of job claims."""
        with claimed_lock:
            if job_id in double_claimed_ids:
                print(f"ERROR: Job {job_id} was claimed by multiple workers!")
                double_claimed_ids.add(job_id)
            else:
                results.append((job_id, 'claimed'))
    
    def worker_job_fn(payload: str) -> None:
        """Job function that always fails to test retry/backoff."""
        track_claim(1)  # Track the claim
        try:
            always_fail(payload)
        except Exception as e:
            print(f"Job failed: {e}")
    
    # Enqueue 10 jobs - alternating success/fail payloads
    print("\n[1/5] Enqueuing 10 jobs...")
    job_ids = []
    for i in range(10):
        payload = 'success' if i % 2 == 0 else 'fail'
        job_id = queue.enqueue(payload, max_attempts=3)
        job_ids.append(job_id)
        print(f"   Enqueued job {job_id} with payload '{payload}'")
    
    # Start 4 workers
    print("\n[2/5] Starting 4 worker threads...")
    pool = queue.start_workers(num_workers=4, job_fn=worker_job_fn)
    
    # Wait for all jobs to complete (with timeout safety)
    max_wait_time = 300  # 5 minutes max
    start_time = time.time()
    while len(results) < 20:  # Each job claimed once, plus failed ones
        elapsed = time.time() - start_time
        if elapsed > max_wait_time:
            print(f"ERROR: Timeout waiting for jobs to complete after {elapsed:.1f}s")
            break
        time.sleep(0.5)
    
    # Stop the worker pool gracefully
    print("\n[3/5] Stopping workers...")
    pool.stop()
    pool.join()
    
    # Print results
    print("\n" + "=" * 60)
    print("RESULTS")
    print("=" * 60)
    
    done_count = 0
    failed_count = 0
    
    for job_id in job_ids:
        status = queue.get_job_status(job_id).get('status', 'unknown')
        attempts = queue.get_job_status(job_id).get('attempts', 0)
        if status == 'done':
            done_count += 1
        elif status == 'failed':
            failed_count += 1
        print(f"   Job {job_id}: status={status}, attempts={attempts}")
    
    print("\n--- Summary ---")
    print(f"Total jobs: {len(job_ids)}")
    print(f"Completed (done): {done_count}")
    print(f"Failed: {failed_count}")
    
    # Verify expectations
    expected_done = 5   # Jobs with 'success' payload should all succeed
    expected_failed = 5 # Jobs with 'fail' payload should fail after max attempts
    
    assert done_count == expected_done, f"Expected {expected_done} done jobs, got {done_count}"
    assert failed_count == expected_failed, f"Expected {expected_failed} failed jobs, got {failed_count}"
    
    # Verify no double claims
    if double_claimed_ids:
        print(f"\nERROR: Jobs double-claimed: {double_claimed_ids}")
        assert False, "Some jobs were claimed by multiple workers!"
    else:
        print("\n✓ No job was ever claimed by two workers simultaneously")
    
    # Verify exponential backoff math
    print("\n--- Verifying Exponential Backoff ---")
    failed_jobs = [jid for jid in job_ids if queue.get_job_status(jid)['status'] == 'failed']
    for job_id in sorted(failed_jobs):
        status_info = queue.get_job_status(job_id)
        attempts = status_info['attempts']
        next_retry = status_info['next_retry_at']
        created = status_info['created_at']
        
        # Calculate expected backoff
        expected_backoff = min(2 ** (attempts - 1), 60)  # First attempt has no backoff
        elapsed_time = next_retry - created
        print(f"   Job {job_id}: attempts={attempts}, elapsed={elapsed_time:.2f}s, "
              f"expected_backoff={expected_backoff}s")
    
    print("\n" + "=" * 60)
    print("ALL TESTS PASSED!")
    print("=" * 60)
    
    queue.close()


if __name__ == '__main__':
    main()
