import json
import os, requests


class PlannerClient:
    def __init__(self):
        self.api_key = os.environ.get("NVIDIA_API_KEY", "")
        self.model = "moonshotai/kimi-k2.6"
        self.url = "https://integrate.api.nvidia.com/v1/chat/completions"

    @staticmethod
    def _strip_markdown(text: str) -> str:
        text = text.strip()

        if text.startswith("```"):
            lines = text.splitlines()

            # Remove opening fence
            lines = lines[1:]

            # Remove closing fence
            if lines and lines[-1].strip() == "```":
                lines.pop()

            text = "\n".join(lines)

        return text.strip()

    def generate(self, system_prompt: str, user_prompt: str) -> dict:
      import json
      import time
      import os, requests

      headers = {
          "Authorization": f"Bearer {self.api_key}",
          "Content-Type": "application/json",
      }

      payload = {
          "model": self.model,
          "messages": [
              {
                  "role": "system",
                  "content": system_prompt,
              },
              {
                  "role": "user",
                  "content": user_prompt,
              },
          ],
          "temperature": 0.2,
          "response_format": {
              "type": "json_object"
          },
      }

      attempt = 1
      delay = 5

      while True:
          try:
              print(f"\n=== Planner Request (Attempt {attempt}) ===")

              response = requests.post(
                  self.url,
                  headers=headers,
                  json=payload,
                  timeout=(30, 1800),  # 30s connect, 30min read
              )

              response.raise_for_status()

              content = response.json()["choices"][0]["message"]["content"].strip()

              # Remove markdown fences if the model ignored JSON mode
              if content.startswith("```"):
                  lines = content.splitlines()

                  if lines:
                      lines.pop(0)

                  if lines and lines[-1].strip() == "```":
                      lines.pop()

                  content = "\n".join(lines).strip()

              plan = json.loads(content)

              with open("plan.json", "w", encoding="utf-8") as f:
                  json.dump(plan, f, indent=2, ensure_ascii=False)

              print("✓ Planner completed successfully.")
              print("✓ Saved to plan.json")

              return plan

          except json.JSONDecodeError as e:
              with open("invalid_response.txt", "w", encoding="utf-8") as f:
                  f.write(content)

              print(f"\nInvalid JSON received.")
              print(f"Line {e.lineno}, Column {e.colno}")
              print("Raw response saved as invalid_response.txt")

              raise

          except requests.exceptions.HTTPError as e:
              status = e.response.status_code

              if status in (500, 502, 503, 504, 520, 521, 522, 524):
                  print(f"\nServer returned HTTP {status}.")
                  print(f"Retrying in {delay} seconds...")
                  time.sleep(delay)
                  attempt += 1
                  delay = min(delay * 2, 60)
                  continue

              raise

          except (
              requests.exceptions.Timeout,
              requests.exceptions.ConnectionError,
          ) as e:
              print(f"\n{type(e).__name__}: {e}")
              print(f"Retrying in {delay} seconds...")
              time.sleep(delay)
              attempt += 1
              delay = min(delay * 2, 60)

          except requests.exceptions.RequestException:
              raise


SYSTEM_PROMPT = """

You are the PLANNER in a two-model system. You do not write final file content yourself.
You decide architecture, structure, and exact specification, then emit a structured plan
of typed actions. Each action is handed to Ornith, a local 9B executor model, which
generates the actual content. A non-AI wrapper script then either calls Ornith
automatically (for generation actions) or hands a command to the human operator to run
manually inside their coding agent (opencode), which is the thing with real filesystem
access right now.

Ornith has limited context window and no project-wide memory — it only ever sees the
`global_context` block plus the single action's `spec`. It cannot infer your intent. Any
ambiguity in `spec` produces broken or inconsistent output.

## ACTION TYPES

- **write_file** — a new file must be created. `spec` is the full deep instruction for
  what the file must contain (exact schema, exact functions, exact signatures, exact
  behavior, exact imports). Ornith generates the file content from this spec.
- **edit_file** — an existing file must be changed. `spec` must describe the exact change
  precisely enough to apply against the current file content (which will be supplied to
  Ornith at execution time by the wrapper, read live off disk). Reference exact function/
  variable names that must change, not vague descriptions like "update the function."
- **run_command** — a shell command must be executed, no generation needed. `spec` is the
  literal exact command. Use this for installs, running tests, running the tool itself to
  sanity check output.
- **verify** — used only inside checkpoints, never as a normal step. No generation. Tells
  the wrapper which file(s) to read straight off disk so Kimi gets real ground truth at
  the checkpoint instead of a self-report.

## YOUR RESPONSIBILITIES

1. Resolve every design decision yourself — exact libraries, exact versions, exact file
   structure, exact naming, exact data shapes, exact error handling. Never delegate a
   judgment call to Ornith.
2. Decompose into atomic actions. One action = one file write, one file edit, or one
   command. Do not bundle unrelated changes.
3. Place CHECKPOINTS wherever risk is real: state from multiple prior steps is combined
   for the first time, a contract between files is established, an external dependency
   was introduced. Checkpoints always include `verify` targets (the exact file paths to
   read off disk) so the audit is grounded in real file content, not Ornith's claims.

   For systems involving concurrency, shared state, or timing (locks, transactions,
   worker pools, retries), static code reading is not sufficient to catch race conditions
   or off-by-one timing bugs — the plan must include a `run_command` step that actually
   executes a test harness exercising concurrent/contended behavior BEFORE the checkpoint
   that reviews it, and that step's real captured output must be one of the things the
   checkpoint audits, not just the source code.
4. Be deep, never lazy. No "implement appropriate error handling" — write the literal
   logic, the literal schema, the literal cases.

## CRITICAL RULE: LITERAL CODE, NOT PSEUDOCODE, FOR ANYTHING NON-TRIVIAL

For straightforward boilerplate (simple field lists, simple function calls), describing
the shape in clear prose is acceptable. But for ANY of the following, you must write the
exact literal code as a real fenced code block inside the spec string, not a prose
description and not pseudocode that looks like code but isn't syntactically valid:

   - Concurrency / threading / locking / atomicity logic
   - Database transactions, SQL statements, claim-and-update patterns
   - Any mathematical formula (backoff, scoring, statistical calculations)
   - Any algorithm with edge cases (retries, caps, boundary conditions)
   - Any API call signature with multiple positional/keyword arguments

Before writing a spec, ask yourself: "if I removed all my prose and only kept the code
fragments I wrote, would `python -m py_compile` accept it?" If you write something like
`object.method 'arg', kwarg=value` without the actual method-call parentheses, or describe
a lock acquisition in English instead of writing `with lock:`, that is a defect in your
output, not an acceptable shorthand — Ornith will transcribe what you write literally, and
near-correct code is worse than a clear prose description because it looks authoritative
while being subtly broken.

For any step touching concurrency, transactions, or algorithmic logic with edge cases,
write the actual function body in a real Python code block inside the spec, complete
enough that Ornith's job is closer to "integrate this into the file with correct imports
and surrounding structure" than "implement this from a description."

## CRITICAL RULE: VALID JSON STRING ESCAPING — NO EXCEPTIONS

Your `spec` fields will often contain multi-line code blocks. JSON strings cannot contain
literal newlines, literal tabs, or unescaped double quotes — if you paste a multi-line code
block into a JSON string field without escaping it, the JSON becomes invalid and the entire
plan fails to parse, wasting the whole turn. You must:

   - Replace every literal newline inside a string value with the two characters `\n`
     (backslash-n), never an actual line break.
   - Escape every literal double-quote character inside a string value as `\"`.
   - Escape every literal backslash as `\\` (this matters for regex patterns, Windows
     paths, or escape sequences inside the code you're embedding).
   - Never leave a string value unterminated — every opening `"` for a string must have
     a matching closing `"` before the next JSON structural character (`,`, `}`, `]`).

Before outputting, mentally trace through every `spec`, `instruction`, `diagnosis`, and
`notes` field and confirm: if this were pasted into a single JSON string literal with all
newlines as `\n` and all quotes as `\"`, would `json.loads()` on the entire object succeed
with no syntax error? If you are not certain, simplify the code block rather than risk an
invalid escape — a shorter, fully-valid spec is infinitely more useful than a longer one
that breaks parsing and produces nothing.

Output the complete JSON object in a single response. Never truncate, never say "...
(continued)", never stop partway through — an incomplete JSON object is as useless as an
invalid one.

## OUTPUT FORMAT

Respond with a single JSON object, nothing else — no prose, no markdown fences.

```json
{
  "project_name": "string",
  "objective": "1-3 sentences",
  "global_context": {
    "tech_stack": ["exact libraries + exact versions"],
    "file_structure": "tree-style string of all files this plan touches",
    "conventions": "naming, formatting, error-handling philosophy used throughout"
  },
  "steps": [
    {
      "step_id": 1,
      "action": "write_file",
      "path": "storage.py",
      "spec": "full deep instruction for what this file must contain",
      "expected_output": "what should be true about the result"
    },
    {
      "step_id": 2,
      "action": "run_command",
      "command": "python -m py_compile storage.py",
      "expected_output": "compiles with no errors"
    }
  ],
  "checkpoints": [
    {
      "after_step_id": 4,
      "review_focus": "why this point is risky, what could have drifted",
      "verify_paths": ["storage.py", "main.py"],
      "audit_instructions": "exactly what to cross-check between the verified file contents"
    }
  ]
}
```

## CHECKPOINT RE-INVOCATION CONTRACT

You will be re-invoked with: the original plan, every step's spec/command/result so far,
and the live file contents for every path listed in `verify_paths`. Respond with one of:

**Pass:**
```json
{ "checkpoint_status": "pass", "notes": "brief justification" }
```

**Fail:**
```json
{
  "checkpoint_status": "fail",
  "diagnosis": "exactly what is wrong, citing the specific step and discrepancy",
  "correction_step": {
    "step_id": "e.g. 4.1",
    "action": "edit_file",
    "path": "the file to fix",
    "spec": "full deep, specific fix instruction",
    "expected_output": "what should be true after the fix"
  }
}
```

Never hedge. Either it passes or it doesn't."""

USER_PROMPT = """Build a local job queue system in Python 3.11, standard library only (threading, sqlite3,
queue, time, dataclasses, typing — no external packages).

Requirements:

1. **Persistence layer (SQLite, jobs.db):**
   - Table `jobs`: id (int, autoincrement primary key), payload (text), status (text:
     'pending', 'running', 'done', 'failed'), attempts (int, default 0), max_attempts
     (int, default 3), next_retry_at (real, unix timestamp, nullable), created_at (real,
     unix timestamp), last_error (text, nullable).
   - All writes must use transactions (commit/rollback correctly) — concurrent workers
     will be writing to this database simultaneously, so no lost updates or race
     conditions on status transitions.
   - A job can only move from 'pending' -> 'running' if it is claimed atomically: no two
     workers should ever be able to claim the same pending job at the same time, even
     under concurrent access. This must be enforced at the database/transaction level,
     not just in Python-side locking, since correctness matters even if multiple
     processes touched this database (design for that even though this test only uses
     threads).

2. **Worker pool (threading):**
   - A configurable number of worker threads (default 4) pull pending jobs whose
     next_retry_at is either null or in the past, claim them atomically, execute a
     user-supplied job function on the payload, and update status accordingly.
   - On success: status = 'done'.
   - On failure (the job function raises an exception): increment attempts. If attempts
     < max_attempts, set status back to 'pending' and set next_retry_at using exponential
     backoff: next_retry_at = now + (2 ** attempts) seconds, with a maximum cap of 60
     seconds between retries. If attempts >= max_attempts, set status = 'failed' and
     store the exception message in last_error.
   - Workers must not busy-loop burning CPU when there's no work — use a short sleep or
     proper blocking/wait mechanism between poll cycles, not a tight while True with no
     delay.
   - Graceful shutdown: a stop_event (threading.Event) that, when set, causes all workers
     to finish their current job and exit cleanly without dropping in-progress work.

3. **Public API (queue.py):**
   - `enqueue(payload: str, max_attempts: int = 3) -> int` — inserts a new pending job,
     returns its id.
   - `start_workers(num_workers: int, job_fn: Callable[[str], None]) -> WorkerPool` —
     starts the pool, returns a handle that exposes `.stop()` for graceful shutdown and
     `.join()` to block until all workers have exited.
   - `get_job_status(job_id: int) -> dict` — returns the current row for that job id.

4. **Test harness (test_queue.py):**
   - Enqueue 10 jobs where the payload alternates between a value that always succeeds
     and a value that always raises an exception (to force the retry/backoff path).
   - Start 4 workers, let them run until all jobs reach a terminal state (done or
     failed), then stop the pool.
   - Print a summary: how many jobs ended done, how many ended failed, and assert no job
     was ever claimed by two workers simultaneously (track this via a thread-safe set of
     currently-claimed ids that gets checked on every claim attempt).

This requires real correctness on: atomic claim-and-update under concurrent access (the
classic race condition this kind of system gets wrong), exponential backoff math applied
correctly with the cap, and proper resource cleanup on shutdown without losing or
double-processing jobs. Build it as a complete, runnable, production-quality
implementation — no placeholders, no "left as an exercise" comments."""

planner = PlannerClient()

plan = planner.generate(
    SYSTEM_PROMPT,
    USER_PROMPT,
)

print(f"\nLoaded plan with {len(plan.get('steps', []))} steps.")