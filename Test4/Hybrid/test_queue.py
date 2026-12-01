import time
import threading
import job_queue as jq
import db
import os

# Remove existing jobs.db if present
if os.path.exists('jobs.db'):
    os.remove('jobs.db')

# Thread-safe set for tracking claimed jobs
claimed = set()
claimed_lock = threading.Lock()

# Monkey-patch db.claim_next_job for double-claim detection
original_claim = db.claim_next_job

def monitored_claim(conn):
    job = original_claim(conn)
    if job is not None:
        job_id = job[0]
        with claimed_lock:
            if job_id in claimed:
                raise AssertionError(f"Job {job_id} double-claimed!")
            claimed.add(job_id)
    return job

# Initialize database
jq.init_db()

# Enqueue 10 jobs with payloads '0'..'9', max_attempts=3
for i in range(10):
    jq.enqueue(str(i), max_attempts=3)

def job_fn(payload: str) -> None:
    val = int(payload)
    if val % 2 == 0:
        pass  # success
    else:
        raise ValueError(f"simulated failure for job {payload}")

# Start 4 workers
pool = jq.start_workers(4, job_fn, claim_fn=monitored_claim)

# Poll job statuses until all are terminal (done or failed) with timeout 60 seconds
start = time.time()
while True:
    all_done = True
    for i in range(1, 11):
        status = jq.get_job_status(i)
        if status.get('status') not in ('done', 'failed'):
            all_done = False
            break
    if all_done:
        break
    if time.time() - start > 60:
        print("Timeout waiting for jobs to finish")
        break
    time.sleep(0.5)

# Stop and join workers
pool.stop()
pool.join()

# Count done and failed from final statuses
done = sum(1 for i in range(1, 11) if jq.get_job_status(i).get('status') == 'done')
failed = sum(1 for i in range(1, 11) if jq.get_job_status(i).get('status') == 'failed')

print(f"Done: {done}, Failed: {failed}")
assert done + failed == 10, "Expected exactly 10 jobs to complete"
print("Test passed.")

if __name__ == '__main__':
    pass
