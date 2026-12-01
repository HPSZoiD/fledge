## Audit 0:
1. The Hermetic Illusion (Violates Axiom A5: Reproducibility)
The Loophole: Your plan mandates freeze_time and network: blocked_except, but the run_witness function completely ignores them. It only injects PYTHONHASHSEED.
The Impact: A test using datetime.now() or making an HTTP call will yield different results on different runs. The verdict is not deterministic.
The Fix: Inject MOCK_CURRENT_TIME environment variables and enforce network-blocking env vars (e.g., HTTPX_OFFLINE=1). Note: True network isolation requires Docker/Namespaces, which should be documented as a prerequisite for L6+ witnesses.
2. The Coverage Ghost Town (Violates Axiom A1: Evidence over Interpretation)
The Loophole: The collect_coverage function is stubbed to return {}. Because all([]) evaluates to True in Python, coverage_ok is always True.
The Impact: A codebase with 0% test coverage will pass the verification contract if the stub isn't replaced. The coverage_floor defined in the witness schema is never parsed or enforced.
The Fix: Implement collect_coverage to actually parse coverage.json (standard output of pytest-cov) and enforce the floor.
3. Syntax & OCR Sabotage (Execution Blockers)
The Loophole: The provided code contains literal spaces in variable names and string literals, likely from OCR/copy-paste artifacts. These will cause immediate NameError or silent logic failures.
ru n_env instead of run_env
fo und instead of found
Value Error instead of ValueError
FCODE_IGNORE_DIRS contains spaces: ".git ", "venv ", " pycache ". Because p.parts does not contain these spaces, rglob will not ignore venv or node_modules, causing massive slowdowns or false matches.
ensure_prompts_dir is called but defined as _ensure_prompts_dir.
The Fix: Sanitize all variable names and string literals.
4. JUnit Disk Reliance (Fragile Evidence Capture)
The Loophole: _parse_junit_root attempts to parse the XML file from disk (project_dir / key) rather than from the captured evidence string.
The Impact: If a cleanup step deletes the XML file after the test runs, or if the test runner streams the XML to stdout instead of a file, the verifier crashes or fails to parse, even though the evidence was successfully captured in memory.
The Fix: Parse the XML directly from the captured dictionary string using ET.fromstring().
5. State Machine Fragility (Unhandled LM Formats)
The Loophole: In handle_checkpoint, if the LM fails to output a "correction_step" key in its JSON response, the code passes the entire diagnosis dictionary to run_one_step, which immediately crashes on step["action"].
The Fix: Add strict validation for the LM's correction payload before execution.


## Audit 1:


## COMPREHENSIVE DVA AUDIT REPORT

### Executive Summary
The Orchestrator implementation **partially implements** the DVA specification but contains **multiple critical loopholes** that violate the Five Axioms. The architecture is sound at a high level, but implementation gaps create escape hatches where determinism can be compromised.

---

### CRITICAL FINDINGS (Must Fix)

#### **CRITICAL-1: A3 Violation — `verify_checkpoint` Does Not Validate `requirements_covered` Against `traceability_matrix`**
**Location:** `verify_checkpoint()` function  
**Issue:** The spec's `traceability_matrix` maps requirements to witnesses. The implementation checks that all requirements have passing witnesses, but it does **NOT** verify that every requirement in `requirements_covered` actually appears in the `traceability_matrix`. A malformed contract could list requirements that have no witness entries at all, and the system would report them as "untraced" but wouldn't catch this at validation time.

**Loophole:** A plan author could claim coverage of REQ-99 but never define any witness for it. The system would report `UNTRACED_REQUIREMENTS` but this is a late-stage failure rather than a contract validation failure.

**Fix:** Add contract validation at load time:
```python
def validate_contract(contract: dict) -> None:
    matrix_reqs = set()
    for witnesses in contract.get("traceability_matrix", {}).values():
        matrix_reqs.update(witnesses)
    covered = set(contract.get("requirements_covered", []))
    if not covered.issubset(matrix_reqs):
        raise ValueError(f"Requirements without witness mappings: {covered - matrix_reqs}")
```

---

#### **CRITICAL-2: A4 Violation — LM Can Inject Arbitrary Keys Into Correction Step**
**Location:** `handle_checkpoint()` line ~520, `collect_pasted_verdict("diagnosis")`  
**Issue:** The spec states: *"The LM may propose witnesses and may explain failures, but it never emits the final pass/fail."* However, the current implementation accepts a JSON blob from the LM via `collect_pasted_verdict()` and only checks for the presence of `"correction_step"`. The LM could include a `"verdict"` key, a `"verdict_override"` key, or other malicious keys that downstream code might honor.

**Loophole:** While the current code doesn't explicitly read a `"verdict"` key from the correction, there's no **schema validation** or **key whitelist** on the LM response. Future modifications or wrapper scripts could accidentally honor such keys.

**Fix:** Strict schema validation:
```python
def validate_correction(correction: dict) -> dict:
    allowed_keys = {"correction_step", "explanation", "lm_notes"}
    if not isinstance(correction, dict):
        raise ValueError("Correction must be a dict")
    for key in correction.keys():
        if key not in allowed_keys:
            raise ValueError(f"Disallowed key in LM response: {key}")
    return correction["correction_step"]
```

---

#### **CRITICAL-3: A4 Violation — `handle_checkpoint` Returns on LM Failure Instead of Hard-Failing**
**Location:** `handle_checkpoint()` ~line 525  
**Issue:** When the LM fails to provide a valid `correction_step`, the code prints an error and **returns** (allowing the orchestrator to continue to the next step). The spec says: *"If the LM fails to provide a valid correction_step, escalate to human."* Returning silently allows the pipeline to continue with a failed checkpoint.

**Loophole:** A checkpoint failure could be silently swallowed, allowing the project to proceed without verification.

**Fix:** Replace `return` with `raise SystemExit(1)` or set a hard failure state that blocks all subsequent steps.

---

#### **CRITICAL-4: A5 Violation — Network Blocking Is Incomplete**
**Location:** `run_witness()` ~line 315  
**Issue:** The code sets `HTTPX_OFFLINE=1` and `NO_NETWORK=1` only when `env.get("network") == "blocked_except"`. However, the spec's schema shows `"network": "blocked_except": ["mock-server:8080"]` — the value is a **list**, not a string. The condition `env.get("network") == "blocked_except"` will be `False` because the actual value would be `["mock-server:8080"]`.

**Loophole:** Network is never actually blocked. External API calls during witness execution can introduce non-determinism.

**Fix:** 
```python
network_config = env.get("network")
if isinstance(network_config, str) and network_config == "blocked_except":
    run_env["HTTPX_OFFLINE"] = "1"
    run_env["NO_NETWORK"] = "1"
elif isinstance(network_config, list):
    # Block all except listed hosts
    run_env["HTTPX_OFFLINE"] = "1"
    run_env["NO_NETWORK"] = "1"
    run_env["ALLOWED_HOSTS"] = ",".join(network_config)
```

---

#### **CRITICAL-5: A1 Violation — `evaluate_pass_when` Missing `mutation_score_gte` Predicate**
**Location:** `evaluate_pass_when()` ~line 254  
**Issue:** The DVA spec explicitly defines `mutation_score_gte` as a predicate in the L8 witness example. The implementation handles `exit_code`, `stdout_contains`, `stdout_not_contains`, `stderr_not_contains`, `junit_failures`, and `junit_errors` — but **NOT** `mutation_score_gte`. Any L8 witness using this predicate will **fail-safe to False**, causing a false FAIL.

**Loophole:** L8 adversarial testing is effectively impossible to pass.

**Fix:** Add:
```python
elif key == "mutation_score_gte":
    actual = parse_mutmut_score(captured, project_dir)  # Need to implement this
    ok = (actual is not None and actual >= expected)
```

---

#### **CRITICAL-6: A1 Violation — `auto_detect_status` Can Declare "done" on Empty Files**
**Location:** `auto_detect_status()` ~line 192  
**Issue:** For `write_file`/`edit_file` actions, if `target.exists()` and `target.stat().st_size == 0`, it returns `"blocked"`. But if the file doesn't exist and isn't found via `rglob`, it returns `"blocked"`. However, there's a race condition: between `target.exists()` check and `target.stat().st_size` check, or if `shutil.move()` creates a zero-byte file, the check happens. More critically, if the LM creates a file with only whitespace or comments (technically non-zero size but functionally empty), it's declared "done".

**Loophole:** The orchestrator can mark a step as complete when the file has no executable content.

**Fix:** Add a content-validity check:
```python
if target.exists():
    content = target.read_text().strip()
    if len(content) == 0 or not any(c.isalnum() for c in content):
        return "blocked"
    return "done"
```

---

### HIGH FINDINGS (Should Fix)

#### **HIGH-1: A5 Violation — No `faketime` Integration for `freeze_time`**
**Location:** `run_witness()` ~line 315  
**Issue:** The spec shows `faketime '{env['freeze_time']}' {full_cmd}` as the implementation pattern. The actual code only sets `MOCK_CURRENT_TIME` environment variable. This only works if the application-under-test explicitly checks this env var. Standard library `time` functions won't be affected.

**Loophole:** Tests involving time-based logic (token expiry, caching, rate limiting) will be non-deterministic.

**Fix:** Use `libfaketime` or a Python wrapper that patches `time`/`datetime` before importing test modules.

---

#### **HIGH-2: A3 Violation — No `traceability_matrix` Enforcement in `verify_checkpoint`**
**Location:** `verify_checkpoint()` ~line 395  
**Issue:** The `traceability_matrix` field from the spec schema is never read. The implementation checks that requirements have passing witnesses, but doesn't verify that the witness-to-requirement mapping matches the declared matrix.

**Loophole:** A witness could claim to cover REQ-1 but actually test nothing related to it. The matrix exists to prevent this misattribution.

**Fix:** Validate that every passing witness's `requirement` field appears in the matrix, and that the matrix's witness IDs exist.

---

#### **HIGH-3: A4 Violation — `launch_recovery_option` Doesn't Validate `correction_step` Schema**
**Location:** `launch_recovery_option()` ~line 473  
**Issue:** Similar to CRITICAL-2, the recovery path accepts arbitrary JSON from the LM. The `correction_step` is passed directly to `run_one_step()` without validation that it contains required fields (`action`, `path`/`command`, etc.).

**Loophole:** A malformed correction could crash the orchestrator or execute unintended commands.

**Fix:** Add a step schema validator before execution.

---

#### **HIGH-4: A1 Violation — `parse_junit_failures` Fragile XML Parsing**
**Location:** `_parse_junit_root()` ~line 223  
**Issue:** The code handles `<testsuites>` → `<testsuite>` nesting, but JUnit XML can have deeply nested structures, `<testcase>` elements with `<failure>` children, and different attribute names (`failures` vs `failure`). If the XML uses a different schema, `parse_junit_failures` returns `None`, which evaluates to `ok = (None == 0)` → `False`, causing a false FAIL.

**Loophole:** Legitimate passing test suites with non-standard JUnit output could be rejected.

**Fix:** Support multiple JUnit formats and handle `None` explicitly:
```python
if actual is None:
    ok = False  # Cannot verify, fail safe
elif expected is None:
    ok = True  # No expectation set
else:
    ok = (actual == expected)
```

---

#### **HIGH-5: A5 Violation — `PYTHONHASHSEED` Only Covers Python**
**Location:** `run_witness()` ~line 315  
**Issue:** `PYTHONHASHSEED` makes Python's `hash()` deterministic, but doesn't cover:
- `random` module state (unless `random.seed()` is called)
- `numpy` random state
- `tempfile` name generation
- Thread scheduling / `asyncio` task ordering
- File system ordering (`os.listdir()`)

**Loophole:** Multi-threaded or randomized algorithms may still behave non-deterministically.

**Fix:** Document that witnesses must internally seed their randomness, or provide a pre-execution wrapper that patches `random`/`numpy.random`.

---

#### **HIGH-6: A4 Violation — `main()` Loop Continues After Checkpoint Failure**
**Location:** `main()` ~line 571  
**Issue:** After `handle_checkpoint()` returns (even on failure/exhaustion), the main loop increments `next_index` and continues. The spec implies that a failed checkpoint should halt execution, but the current code allows progression.

**Loophole:** A project with a failed checkpoint can reach "ALL STEPS COMPLETE" without ever passing verification.

**Fix:** Check return value from `handle_checkpoint`:
```python
checkpoint_passed = handle_checkpoint(...)
if not checkpoint_passed:
    print("!!! CHECKPOINT FAILED — HALTING")
    raise SystemExit(1)
```

---

### MEDIUM FINDINGS

#### **MEDIUM-1: A5 Violation — `blocked_except` Host List Not Implemented**
**Location:** `run_witness()`  
**Issue:** The spec schema shows `"network": "blocked_except": ["mock-server:8080"]` as a key-value where the value is a list of allowed hosts. The implementation treats `network` as a string. There's no mechanism to allow specific hosts while blocking others.

#### **MEDIUM-2: A1 Violation — Coverage Collection Only Reads `coverage.json`**
**Location:** `collect_coverage()` ~line 337  
**Issue:** The function only looks for `coverage.json` in the project root. Different tools (pytest-cov, coverage.py, nyc, cargo-tarpaulin) output to different paths. No fallback or configuration option exists.

#### **MEDIUM-3: A3 Violation — `requirements_covered` Not Validated at Plan Load**
**Location:** `load_json()` ~line 27  
**Issue:** No validation ensures that `checkpoints` reference valid `requirements_covered` entries from a top-level `requirements[]` block.

#### **MEDIUM-4: A5 Violation — No File System Isolation**
**Location:** `run_witness()`  
**Issue:** Witnesses run in the project directory with full read/write access. A buggy witness could modify source files, affecting subsequent witnesses. The spec mentions "isolated FS" but this isn't implemented.

---

### LOW / INFO FINDINGS

#### **LOW-1:** `FCODE_IGNORE_DIRS` includes `"prompts"` which is also used for temp files — potential conflict if a project has a `prompts` package.

#### **LOW-2:** `_output_suggests_escalation` uses simple keyword matching that could false-positive on legitimate output containing words like "escalate" in comments.

#### **LOW-3:** The `export_recovery_payload` function reads ALL `.py` files into memory — could OOM on large projects.

#### **LOW-4:** No rate limiting or budget tracking on LM calls during correction loops.

---

## VERDICT: ARCHITECTURAL COMPLIANCE MATRIX

| Axiom | Status | Gap Summary |
|-------|--------|-------------|
| **A1** | ⚠️ PARTIAL | Missing `mutation_score_gte`; fragile JUnit parsing; empty-file loophole |
| **A2** | ✅ PASS | Design preserves falsification semantics; no confirmation bias in code |
| **A3** | ❌ FAIL | `traceability_matrix` ignored; no contract validation; matrix not enforced |
| **A4** | ❌ FAIL | LM responses not strictly validated; checkpoint failures don't halt; correction can be bypassed |
| **A5** | ❌ FAIL | `freeze_time` incomplete; network blocking broken; FS not isolated; randomness not fully controlled |

**Overall: NOT BULLETPROOF.** The implementation achieves ~60% of the DVA specification's guarantees. The remaining 40% consists of critical gaps where the "two answers" ambiguity can still leak through.

---

## REQUIRED FIXES FOR BULLETPROOF STATUS

To make this bulletproof, you must implement:

1. **Contract Validator** — Run before any verification to ensure `traceability_matrix` covers all `requirements_covered` and all witness IDs exist.
2. **LM Response Sanitizer** — Whitelist-only JSON parsing; reject any key not in `{"correction_step", "explanation"}`.
3. **Hard Failure on Checkpoint Exhaustion** — `SystemExit(1)` when `max_correction_rounds` reached.
4. **Hermetic Execution Wrapper** — Use `faketime` + `unshare` (Linux) or Docker containers for true FS/network isolation.
5. **Complete Predicate Set** — Implement `mutation_score_gte`, `junit_skipped`, `file_exists`, `file_hash`, etc.
6. **Schema Validation for Steps** — Every `run_one_step` input must pass `jsonschema` validation before execution.

The architecture is correct. The implementation needs these six hardening measures to match the specification's rigor.

## Audit 2
SECOND AUDIT: REMAINING CRITICAL ISSUES
🔴 CRITICAL-1: Escalation Flow Is Broken
Line 721: verdict = validate_correction(raw_verdict) — validate_correction only allows keys {correction_step, explanation, lm_notes}. But escalation responses contain escalation_status, replacement_step, and steps. This will always raise ValueError and HALT. The code tries to access raw_verdict.get("escalation_status") on line 723 after the validation that would have already crashed on line 721.
Fix: Escalation needs its own validator, or validate_correction needs an escalation_mode parameter.
🔴 CRITICAL-2: validate_contract Is Incomplete
Missing checks for:
pass_when on every witness (crash at witness["pass_when"])
verdict_policy existence (crash at contract["verdict_policy"])
environment existence (crash at contract["environment"])
witnesses is a list (iteration crash)
Matrix values are lists (string would iterate over chars)
Layer values exist in LAYER_RANK (KeyError)
min_layer_for_pass exists in LAYER_RANK (KeyError)
🔴 CRITICAL-3: pending_correction From State File Is Unvalidated
Line ~697: run_one_step(state["pending_correction"], ...) — A tampered .state.json can inject arbitrary commands. Must validate with validate_step_schema.
🔴 CRITICAL-4: Dict Access Without .get() Throughout
The code uses contract["verdict_policy"], contract["environment"], witness["pass_when"], witness["id"], witness["layer"], witness["requirement"], policy["min_layer_for_pass"] directly. Any missing key = KeyError = unhandled crash. The DVA spec requires graceful degradation with explicit FAIL reasons.
🟠 HIGH-5: save_state Is Not Atomic
Crash during write_text corrupts .state.json. Use temp file + os.replace().
🟠 HIGH-6: replan_full Doesn't Persist Plan to Disk
If orchestrator crashes after replan_full, the original plan is reloaded on restart, losing the replanned steps.
🟠 HIGH-7: Time Freezing Depends on Optional faketime
If faketime isn't installed, only MOCK_CURRENT_TIME env var is set — standard library time/datetime are unaffected. Witnesses must explicitly read this env var. Not true hermetic time.
🟠 HIGH-8: PYTHON_RANDOM_SEED Is Not Standard
Python's random module does not read this env var. Witnesses must explicitly call random.seed(). The env var is a no-op for standard library randomness.
🟠 HIGH-9: Witnesses Inherit Full Host Environment
os.environ.copy() passes secrets, PATH, locale, timezone settings to witnesses. True hermetic execution requires a minimal clean environment.
🟡 MEDIUM-10: _parse_pasted_json Has No Error Handling
Invalid JSON from LM = unhandled JSONDecodeError.
🟡 MEDIUM-11: collect_pasted_verdict Has No EOF Handling
If stdin is a pipe/redirect without END, crashes with EOFError.
🟡 MEDIUM-12: JUnit XML Namespace Handling Missing
pytest with xunit2 format emits namespaced XML (<testsuite xmlns="...">). ET.fromstring won't match bare tag names.
🟢 LOW-13: Temp Prompt Files Never Cleaned Up
prompts/temp_prompt_step_*.txt accumulate indefinitely.
🟢 LOW-14: Opencode Check Prevents --help Without Binary Installed
Module-level SystemExit on import blocks python orchestrator.py --help

## Audit 3
 Orchestrator.py (JUnit Parser)
Status: Mostly right, but contains a file I/O bug and an XML namespace vulnerability.

Issues Found:

Redundant Disk I/O (Potential Failure Point): In run_witness, the engine already reads the XML file from disk and stores its text content in the captured dictionary (e.g., captured["reports/auth_unit.xml"] = "<xml>...</xml>"). Your _parse_junit_root ignores this text and attempts to read the file from disk again using project_dir / key. If the file system state changes between capture and parsing (e.g., in a concurrent environment or cleanup script), the verifier will crash or return None. A pure function must operate solely on its inputs.
Namespace Blind Spot: Pytest and some Java runners occasionally wrap JUnit XML in namespaces (e.g., <testsuites xmlns="http://something">). Your code checks if root.tag == "testsuites", which will fail if the tag is actually {http://something}testsuites. This will cause the parser to look for failures="0" on the <testsuites> wrapper instead of the inner <testsuite>, returning None (which fails the predicate).

verifiers/import_graph.py
Status: Mostly right, but contains a strictness violation that breaks Axiom 1 (Evidence over interpretation).

Issues Found:

Silent Exception Swallowing: The except Exception: pass block silently skips files that fail to parse. If L0 (Syntax) somehow passed but L1 encounters a file it cannot read due to encoding issues or partial writes, the verifier will just ignore it. This leads to false positives. A deterministic verifier must fail loudly.
Noise from Private Symbols: Capturing all FunctionDef and ClassDef means it captures private helper functions (e.g., _helper_func). If the expected JSON contract only lists public API endpoints, the symmetric difference (^) will flag all private functions as mismatches, creating unmanageable noise.
Missing __init__.py Awareness: py.stem turns src/auth/__init__.py into __init__. This is fine if your --expect JSON also uses __init__ as keys, but it's fragile.

