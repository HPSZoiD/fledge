import queue
import threading
import time
import sys


def job_fn(payload: str) -> None:
    if payload == "fail":
        raise ValueError("intentional failure")
    # success path: just sleep a tiny bit to simulate work
    time.sleep(0.01)


class ThreadSafeSet:
    def __init__(self):
        self._set = set()
        self._lock = threading.Lock()

    def add(self, item):
        with self._lock:
            self._set.add(item)

    def __contains__(self, item):
        with self._lock:
            return item in self._set

    def discard(self, item):
        with self._lock:
            self._set.discard(item)


def main() -> int:
    # Clean up any existing database for a fresh start
    import os
    db_path = 'jobs.db'
    if os.path.exists(db_path):
        os.remove(db_path)

    # Import queue (which will create the table at module load time)
    import importlib
    import queue as q_module
    importlib.reload(q_module)

    # Enqueue 10 jobs: payloads alternating between "success" and "fail", starting with "success"
    job_ids = []
    for i in range(10):
        payload = "success" if i % 2 == 0 else "fail"
        job_id = q_module.enqueue(payload, max_attempts=3)
        job_ids.append(job_id)

    # Create a ThreadSafeSet instance for double-claim detection
    claimed = ThreadSafeSet()

    # Start 4 workers with the pool
    pool = q_module.WorkerPool(4, job_fn, claim_set=claimed)
    pool.start()

    # Wait until all jobs reach a terminal state (done or failed)
    terminal = {'done', 'failed'}
    max_iterations = 100  # safety limit to prevent infinite loop
    iteration = 0
    while True:
        all_done = True
        for jid in job_ids:
            status = q_module.get_job_status(jid).get('status')
            if status not in terminal:
                all_done = False
                break
        if all_done:
            break
        time.sleep(0.2)
        iteration += 1
        if iteration >= max_iterations:
            print("ERROR: Timeout waiting for jobs to complete!")
            return 1

    # Stop the pool
    pool.stop()
    pool.join(timeout=5)

    # Count how many jobs are done and how many failed
    done_count = 0
    failed_count = 0
    double_claim_found = False

    for jid in job_ids:
        status_info = q_module.get_job_status(jid)
        if not status_info:
            continue
        status = status_info['status']
        last_error = status_info.get('last_error', '')

        if status == 'done':
            done_count += 1
        elif status == 'failed':
            failed_count += 1
            # Check for double-claim error
            if last_error == "Double claim detected":
                print(f"ERROR: Double claim detected for job {jid}")
                double_claim_found = True

    # Print summary
    print(f"Done: {done_count}")
    print(f"Failed: {failed_count}")

    # Assert that done_count == 5 and failed_count == 5 (since 5 successes and 5 failures after max retries)
    if done_count != 5:
        print(f"ERROR: Expected 5 done jobs, got {done_count}")
        return 1

    if failed_count != 5:
        print(f"ERROR: Expected 5 failed jobs, got {failed_count}")
        return 1

    # Assert that no double-claim occurred
    if double_claim_found:
        print("Double claim assertion failed!")
        return 1

    print("All tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
