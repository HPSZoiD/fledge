import time
from storage import init_db
from queue import enqueue, start_workers, get_job_status

def main():
    init_db()

    def job_func(payload: str) -> None:
        if payload == "success":
            return
        else:
            raise Exception(f"Intentional failure for {payload}")

    # Enqueue 10 jobs
    job_ids = []
    for i in range(10):
        if i % 2 == 0:
            jid = enqueue("success", max_attempts=3)
        else:
            jid = enqueue("fail", max_attempts=3)
        job_ids.append(jid)

    # Start workers
    pool = start_workers(num_workers=4, job_fn=job_func)

    # Wait for all terminal
    while True:
        statuses = [get_job_status(jid)["status"] for jid in job_ids]
        if all(s in ("done", "failed") for s in statuses):
            break
        time.sleep(0.2)

    pool.stop()
    pool.join()

    # Summary
    done_count = sum(1 for jid in job_ids if get_job_status(jid)["status"] == "done")
    failed_count = sum(1 for jid in job_ids if get_job_status(jid)["status"] == "failed")
    print(f"Done: {done_count}, Failed: {failed_count}")

    assert done_count == 5, f"Expected 5 done, got {done_count}"
    assert failed_count == 5, f"Expected 5 failed, got {failed_count}"
    assert len(pool.double_claim_ids) == 0, f"Double claims detected: {pool.double_claim_ids}"
    print("No double claim detected.")
    print("Test passed.")

if __name__ == "__main__":
    main()
