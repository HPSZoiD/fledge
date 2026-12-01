import queue
import threading
import time
import sys


def job_fn(payload: str) -> None:
    if payload == "fail":
        raise ValueError("intentional failure")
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
    # Import queue module (table is created at import time via _init_db)
    import queue as job_queue

    # Enqueue 10 jobs: alternating success/fail, starting with success
    payloads = ["success", "fail"] * 5
    job_ids = []
    for payload in payloads:
        jid = job_queue.enqueue(payload, max_attempts=3)
        job_ids.append(jid)

    # Create thread-safe set for double-claim detection
    claimed = ThreadSafeSet()

    # Start workers
    pool = job_queue.start_workers(4, job_fn, claim_set=claimed)

    # Wait until all jobs reach terminal state
    terminal = {"done", "failed"}
    while True:
        all_done = True
        for jid in job_ids:
            status = job_queue.get_job_status(jid).get("status")
            if status not in terminal:
                all_done = False
                break
        if all_done:
            break
        time.sleep(0.2)

    # Stop the pool
    pool.stop()
    pool.join()

    # Count done and failed
    done_count = 0
    failed_count = 0
    for jid in job_ids:
        st = job_queue.get_job_status(jid).get("status")
        if st == "done":
            done_count += 1
        elif st == "failed":
            failed_count += 1

    print(f"Done: {done_count}")
    print(f"Failed: {failed_count}")

    # Assert correct counts
    assert done_count == 5, f"Expected 5 done, got {done_count}"
    assert failed_count == 5, f"Expected 5 failed, got {failed_count}"

    # Assert no double-claim occurred
    for jid in job_ids:
        st = job_queue.get_job_status(jid)
        if st.get("status") == "failed" and st.get("last_error") == "Double claim detected":
            print("Double claim assertion failed!")
            sys.exit(1)

    print("All tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
