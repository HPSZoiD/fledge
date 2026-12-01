# Test Comparisons — Base vs Hybrid

---

## Test2: Job Queue System

### Prompt
> Build a local job queue system in Python 3.11, standard library only. Requirements:
> - Persistence layer (SQLite, `jobs.db`) with atomic job claiming via transactions
> - Worker pool (threading) with configurable workers, exponential backoff (capped at 60s), graceful shutdown
> - Public API: `enqueue()`, `start_workers()`, `get_job_status()`
> - Test harness: 10 alternating success/fail jobs, 4 workers, verify no double-claims, verify backoff math

### Base Output — `Test2/Base/`

**Architecture:** Modular OOP design with 4 files:
- `jobs.py` — `Job` dataclass + `JobRepository` with SQLite operations. Creates a fresh `sqlite3.Connection` per call via `_get_connection()`. Uses `SELECT ... FOR UPDATE` for atomic claim.
- `worker.py` — `WorkerPool` class with per-worker thread loop, `_stop_event` for graceful shutdown, `_currently_claimed_ids` set for double-claim tracking.
- `queue.py` — Public API `JobQueue` class wrapping the repository and worker pool.
- `test_queue.py` — Enqueues 10 alternating jobs, starts 4 workers, tracks claims in a `double_claimed_ids` set, asserts exact counts and no double-claims.

**Key characteristics:**
- `JobRepository.claim_job()` uses `SELECT ... FOR UPDATE` / `UPDATE` separated across two connections — **not truly atomic** (gap between select and update).
- Exponential backoff: `min(2 ** attempts, 60)` — but uses `job.attempts + 1` as the exponent base, so first retry = `2^1 = 2s`.
- `test_queue.py` uses `always_fail` for all jobs, never actually runs the success path correctly (the `worker_job_fn` always calls `always_fail` regardless of payload).

### Hybrid Output — `Test2/Hybrid/`

**Architecture:** Two files:
- `storage.py` — Standalone SQLite functions with `BEGIN IMMEDIATE` transactions. Uses `RETURNING` clause for atomic claim-and-update in a single statement. Sets `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=5000`.
- `queue.py` — `WorkerPool` class + module-level `enqueue()` / `start_workers()` / `get_job_status()` functions.

**Key characteristics:**
- `claim_job()` uses `BEGIN IMMEDIATE` + `UPDATE ... WHERE id = (SELECT ...) RETURNING ...` — **truly atomic** claim in one round-trip.
- Exponential backoff: `min(2 ** attempts, 60)` — uses the current attempts value (before increment) so backoff timing differs from Base.
- Has explicit `double_claim_ids` tracking and handling logic (when a double-claim is detected, it skips processing but leaves the job in 'running' state — a potential orphan issue).
- `test_queue.py` correctly uses payload to branch between success and failure.

### Key Differences

| Aspect | Base | Hybrid |
|---|---|---|
| **Atomic claim** | `SELECT ... FOR UPDATE` then `UPDATE` — not fully atomic | `BEGIN IMMEDIATE` + `UPDATE ... RETURNING` — fully atomic |
| **Backoff formula** | `min(2 ** (attempts+1), 60)` — starts at 2s | `min(2 ** attempts, 60)` — starts at 1s |
| **Connections** | New connection per operation | Shared connection per worker thread |
| **Pragma settings** | None | `WAL` + `busy_timeout=5000` |
| **Double-claim handling** | Just tracks in a set for assertion | Detects, logs, but may leave orphans |
| **Test correctness** | Always calls `always_fail` regardless of payload | Correctly branches on success/fail payload |
| **Modularity** | 4 files, clean OOP separation | 2 files, more monolithic |

---

## Test3: SQL AST Builder

### Prompt
> Write a single, self-contained Python file implementing a "Type-Safe SQL AST Builder":
> - Custom recursive descent parser (no sqlparse/regex for structural parsing)
> - Support nested subqueries, multiple JOIN types, complex WHERE with AND/OR precedence
> - SchemaRegistry for column/table validation, raises `SchemaValidationError`
> - Auto-quote reserved keywords, handle aliases
> - Minimum 5 unit tests including `(A OR B) AND C` vs `A OR (B AND C)` precedence

### Base Output — `Test3/Base/`

**File:** `sql_ast_builder.py` (~1174 lines)

**Architecture:** Complete SQL AST builder with:
- `Tokenizer` — tokenizes SQL into `Token` objects
- `ASTNode` hierarchy — `SelectStmt`, `ColumnRef`, `BinaryOp`, `Subquery`, `FromClause`, `Join`, `WhereClause`, `GroupByClause`, `HavingClause`, `OrderByClause`, etc.
- `Parser` — recursive descent parser with proper operator precedence (`OR` < `AND` < comparison < add/mul < unary)
- `SchemaRegistry` — validates table/column names against a schema dict
- `SQLBuilder` — converts AST back to SQL string
- `build_query()` / `build_sql()` entry points
- 10 tests in `__main__` block including AND/OR precedence, subqueries, JOINs, GROUP BY/HAVING, schema validation, and reserved keyword quoting

**Key characteristics:**
- Fully implements the prompt's requirements: recursive descent parser, subqueries, JOINs, AND/OR precedence, schema validation, auto-quoting.
- Tests 3 and 4 specifically verify `(A OR B) AND C` vs `A OR (B AND C)` are parsed differently.
- The `SQLBuilder.build()` has a bug: it generates `SELECT` + `DISTINCT` as separate tokens in a way that produces malformed SQL (missing column separators).
- Some parse methods have issues (e.g., `_parse_from_clause` uses an undefined variable `join` instead of the correct `Join` node).

### Hybrid Output — `Test3/Hybrid/`

**Files:** `queue.py`, `test_queue.py`

**Content:** This is a **job queue system**, not a SQL AST Builder. It contains:
- SQLite-backed job queue with `_init_db()`, `_claim_job()`, `enqueue()`, `get_job_status()`
- `WorkerPool` class with thread-based workers, exponential backoff, double-claim detection via `claim_set`
- `test_queue.py` — enqueues 10 alternating success/fail jobs, uses 4 workers, asserts 5 done / 5 failed

**Mismatch:** The Hybrid implementation does **not** address the Test3 prompt at all. It is a completely different system (a job queue, similar to Test2/Hybrid).

### Key Differences

| Aspect | Base | Hybrid |
|---|---|---|
| **Matches prompt?** | Yes — full SQL AST Builder | No — implements a job queue instead |
| **Parser** | Recursive descent parser for SQL | None |
| **AST** | Full AST node hierarchy | None |
| **Schema validation** | `SchemaRegistry` with `SchemaValidationError` | None |
| **Reserved keyword quoting** | Implemented | None |
| **Tests** | 10 tests covering precedence, subqueries, JOINs, validation | Job queue test (5 done / 5 failed) |
| **Code volume** | ~1174 lines | ~300 lines (job queue) |

---

## Test4: CRDT Text Editing Engine

### Prompt
> Write a single Python file implementing a minimal CRDT-based text editing engine:
> - `CharacterNode` class with unique ID (site_id + sequence_number), value, left/right pointers
> - Concurrent insertion with deterministic tie-breaking (lower site_id wins, higher sequence_number wins)
> - Tombstone-based deletion (marked `visible=False`)
> - `sync_state()` that is commutative and idempotent
> - Complex simulation: 3 users, insert "Hello", delete first char + insert "World", insert "!", final result "elloWorld!"
> - Edge case: insert after tombstoned node

### Base Output — `Test4/Base/`

**File:** `crdt_text_engine.py` (~650 lines)

**Architecture:** Complete CRDT engine with:
- `CharacterNode` — linked list node with `site_id`, `sequence_number`, `value`, `visible` (tombstone), `left`/`right` pointers, `__lt__` for deterministic ordering
- `insert_after()` — concurrent insertion with tie-breaking, `insert_multiple_after()` for bulk inserts
- `delete()` — tombstone marking
- `sync_state()` — merges two states by collecting all nodes and sorting deterministically
- Module-level helper functions: `get_string()`, `get_all_nodes()`, `get_visible_nodes()`
- Complex simulation in `main()` with 3 users producing "elloWorld!"
- Edge case test: inserting "X" after a tombstone
- Verifies commutativity and idempotency of `sync_state()`

**Key characteristics:**
- Implements all prompt requirements: `CharacterNode`, concurrent insertion with tie-breaking, tombstone deletion, `sync_state`, 3-user simulation, insertion after tombstone.
- The `sync_state()` sorts only by `site_id` (not using the full `__lt__` comparator), which could lead to incorrect ordering for same-site nodes.
- Linked list pointer manipulation has several issues (incorrect traversal in `_update_pointers`, infinite loops possible).
- The simulation manually manipulates linked list pointers in `main()` rather than using `insert_after()` — the 3-user scenario is hardcoded.

### Hybrid Output — `Test4/Hybrid/`

**Files:** `db.py`, `job_queue.py`, `test_queue.py`

**Content:** This is another **job queue system**, not a CRDT engine. It contains:
- `db.py` — SQLite operations: `init_db()`, `claim_next_job()`, `mark_job_done()`, `mark_job_failed()`, `enqueue()`, `get_job_status()`
- `job_queue.py` — `WorkerPool` and `start_workers()` with concurrent worker threads
- `test_queue.py` — Enqueues 10 jobs (even IDs succeed, odd IDs fail), 4 workers, asserts 5 done / 5 failed, monkey-patches `claim_next_job` for double-claim detection

**Mismatch:** The Hybrid implementation does **not** address the Test4 prompt at all. It is a job queue system, similar to Test2/Hybrid and Test3/Hybrid.

### Key Differences

| Aspect | Base | Hybrid |
|---|---|---|
| **Matches prompt?** | Yes — full CRDT text engine | No — implements a job queue instead |
| **Data structure** | Linked list of `CharacterNode` | SQLite `jobs` table |
| **Concurrency model** | Deterministic merge via sorting | Thread workers + DB transactions |
| **Tombstone mechanism** | `visible=False` flag | N/A |
| **sync_state()** | Commutative & idempotent merge | N/A |
| **Edge case** | Insert after tombstone | N/A |
| **Code volume** | ~650 lines | ~260 lines (job queue) |

---

## Summary

| Test | Prompt Topic | Base | Hybrid |
|---|---|---|---|
| **Test2** | Job Queue System | ✅ Full job queue (4 files, OOP) | ✅ Job queue (2 files, functional style) |
| **Test3** | SQL AST Builder | ✅ Complete SQL parser/builder | ❌ **Job queue** (not related to prompt) |
| **Test4** | CRDT Text Engine | ✅ Complete CRDT engine | ❌ **Job queue** (not related to prompt) |

The Base implementations for all three tests correctly address their respective prompts. The Hybrid implementations for **Test3 and Test4** are job queue systems that do **not** match their assigned prompts — they appear to be copies/adaptations of the Test2 job queue pattern rather than implementations of the SQL AST Builder or CRDT Text Engine.
