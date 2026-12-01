"""
orchestrator_dva.py — Fledge Automated Plan Executor (Deterministic Verification Architecture)
Bulletproof implementation v3 — all audit findings addressed.
"""
import argparse
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

# ── Configuration ──────────────────────────────────────────────────────────
FCODE_IGNORE_DIRS = {
    ".git", "venv", "env", "__pycache__", ".pytest_cache", "node_modules",
    "test1", "test2", "test3", "test4", "archive", "prompts",
}

LAYER_RANK = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5, "L6": 6, "L7": 7, "L8": 8}

OPENCODE_BIN: str = ""  # Set in main() after shutil.which() lookup

# ── JSON / State helpers ──────────────────────────────────────────────────
def load_json(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace == -1 or last_brace == -1 or last_brace < first_brace:
        print("\n!! No valid JSON object boundaries found in the plan file.")
        raise SystemExit(1)
    text = text[first_brace:last_brace + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        print(f"\n!! JSON parse failed: {e}")
        raise SystemExit(1)


def load_state(state_path: Path) -> dict:
    if state_path.exists():
        return json.loads(state_path.read_text(encoding="utf-8"))
    return {"log": [], "next_index": 0, "pending_correction": None, "checkpoint_log": []}


def save_state(state_path: Path, state: dict) -> None:
    """FIX: Atomic write to prevent corruption on crash."""
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(state_path))


# ── Direct command execution ──────────────────────────────────────────────
def execute_command(command: str, project_dir: Path, timeout_seconds: int = 120) -> dict:
    try:
        result = subprocess.run(
            command, shell=True, cwd=str(project_dir),
            capture_output=True, text=True, timeout=timeout_seconds,
        )
        return {
            "command": command, "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr, "timed_out": False,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "command": command, "exit_code": None,
            "stdout": e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""),
            "stderr": e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""),
            "timed_out": True,
        }


def print_command_result(result: dict) -> None:
    print("\n" + "-" * 70)
    status = "TIMED OUT" if result["timed_out"] else f"exit code {result['exit_code']}"
    print(f"COMMAND EXECUTED ({status}): {result['command']}")
    if result["stdout"]:
        print("\n[STDOUT]")
        stdout = result["stdout"]
        if len(stdout) > 5000:
            print(stdout[:2500] + f"\n  ... ({len(stdout) - 5000} chars truncated) ...\n" + stdout[-2500:])
        else:
            print(stdout)
    if result["stderr"]:
        print("\n[STDERR]")
        stderr = result["stderr"]
        if len(stderr) > 3000:
            print(stderr[:1500] + f"\n  ... ({len(stderr) - 3000} chars truncated) ...\n" + stderr[-1500:])
        else:
            print(stderr)
    print("-" * 70)


# ── Prompt building & Opencode Execution ──────────────────────────────────
def build_executor_prompt(step: dict, global_context: dict) -> str:
    action = step["action"]
    lines = [f"[STEP {step.get('step_id', '?')} — {action.upper()}]", ""]
    lines.append("Global context for this project:")
    lines.append(json.dumps(global_context, indent=2))
    lines.append("")

    if action == "write_file":
        lines.append(f"Create file EXACTLY at this path: {step.get('path', '')}")
        lines.append("CRITICAL: Write the file to the exact path specified above. Do not wrap it in any new project subdirectories (even if mentioned in global context).")
        lines.append("\nSpec — generate the full file content per this and write it to disk:")
        lines.append(step.get("spec", ""))
    elif action == "edit_file":
        lines.append(f"Edit existing file: {step.get('path', '')}")
        lines.append("Read the current file content first, then apply this change:")
        lines.append(step.get("spec", ""))
    elif action == "run_command":
        lines.append("Run this exact command:")
        lines.append(f"    {step.get('command') or step.get('spec', '')}")

    lines.append(f"\nExpected outcome: {step.get('expected_output', '')}")
    return "\n".join(lines)


def print_step(step: dict, global_context: dict) -> None:
    print("\n" + "=" * 70)
    print("ORCHESTRATOR — SENDING TO EXECUTOR")
    print("=" * 70)
    prompt = build_executor_prompt(step, global_context)
    if len(prompt) > 2000:
        print(prompt[:1000] + f"\n  ... ({len(prompt) - 2000} chars omitted) ...\n" + prompt[-1000:])
    else:
        print(prompt)
    print("=" * 70)


def _ensure_prompts_dir(project_dir: Path) -> Path:
    prompts_dir = project_dir / "prompts"
    prompts_dir.mkdir(exist_ok=True)
    return prompts_dir


def run_opencode_step(step: dict, global_context: dict, project_dir: Path, timeout: int) -> dict:
    """Execute a write_file or edit_file step via opencode subprocess."""
    prompt = build_executor_prompt(step, global_context)
    prompts_dir = _ensure_prompts_dir(project_dir)
    step_id = step.get("step_id", "unknown")
    temp_prompt_path = prompts_dir / f"temp_prompt_step_{step_id}.txt"
    temp_prompt_path.write_text(prompt, encoding="utf-8")

    # Use shell pipe to send file contents to stdin (works reliably on Windows)
    cmd = f'type "{temp_prompt_path.resolve()}" | "{OPENCODE_BIN}" run --auto --format json'

    print(f"\n  -> invoking opencode (timeout={timeout}s)...")
    print(f"  -> (prompt written to {temp_prompt_path})")

    try:
        result = subprocess.run(
            cmd,
            shell=True,
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "command": cmd,
            "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr, "timed_out": False,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "command": cmd,
            "exit_code": None,
            "stdout": e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""),
            "stderr": e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""),
            "timed_out": True,
        }


def _output_suggests_escalation(stdout: str) -> bool:
    if not stdout:
        return False
    keywords = ["escalate", "exhausted", "refuse", "cannot complete", "hit limit", "giving up"]
    lower_stdout = stdout.lower()
    if any(kw in lower_stdout for kw in keywords):
        return True
    for line in stdout.strip().splitlines():
        try:
            event = json.loads(line)
            text = event.get("content", "") or event.get("text", "") or event.get("message", "")
            if text and any(kw in text.lower() for kw in keywords):
                return True
        except Exception:
            pass
    return False


def auto_detect_status(result: dict, step: dict, project_dir: Path) -> str:
    """Determine step status with strict content validity checks."""
    if result["timed_out"]:
        return "blocked"
    if result["exit_code"] != 0:
        return "escalate" if _output_suggests_escalation(result.get("stdout", "")) else "blocked"

    if step["action"] in ("write_file", "edit_file"):
        target = project_dir / step["path"]
        if target.exists():
            try:
                content = target.read_text(encoding="utf-8").strip()
                if not content or not any(c.isalnum() for c in content):
                    if not step.get("spec", "").strip():
                        return "done"
                    print("  -> WARNING: file exists but is empty (and spec is not empty)")
                    return "blocked"
                return "done"
            except Exception:
                return "blocked"
        else:
            filename = Path(step["path"]).name
            found = [
                p for p in project_dir.rglob(filename)
                if not any(ignored in p.parts for ignored in FCODE_IGNORE_DIRS)
            ]
            if found:
                found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                actual_file = found[0]
                try:
                    rel_path = actual_file.relative_to(project_dir)
                except ValueError:
                    rel_path = actual_file
                print(f"  -> WARNING: file was created in wrong directory: {rel_path}")
                print(f"  -> AUTO-FIX: moving it to the correct path: {step['path']}")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(actual_file), str(target))
                try:
                    content = target.read_text(encoding="utf-8").strip()
                    if not content or not any(c.isalnum() for c in content):
                        if not step.get("spec", "").strip():
                            return "done"
                        print("  -> WARNING: file exists but is empty (and spec is not empty)")
                        return "blocked"
                    return "done"
                except Exception:
                    return "blocked"
            if _output_suggests_escalation(result.get("stdout", "")):
                return "escalate"
            return "blocked"
    return "done"


# ── DVA: Deterministic Verification Engine ────────────────────────────────
def validate_contract(contract: dict) -> None:
    """
    FIX: Comprehensive contract validation against DVA Axioms.
    Raises ValueError with explicit message on any violation.
    """
    if not isinstance(contract, dict):
        raise ValueError("Contract must be a dictionary.")

    # Required top-level keys
    required_top = ["environment", "witnesses", "verdict_policy"]
    for key in required_top:
        if key not in contract:
            raise ValueError(f"Contract missing required key: '{key}'.")

    env = contract["environment"]
    if not isinstance(env, dict):
        raise ValueError("Contract 'environment' must be a dictionary.")

    witnesses = contract["witnesses"]
    if not isinstance(witnesses, list):
        raise ValueError("Contract 'witnesses' must be a list.")

    policy = contract["verdict_policy"]
    if not isinstance(policy, dict):
        raise ValueError("Contract 'verdict_policy' must be a dictionary.")

    # Validate verdict_policy
    if "min_layer_for_pass" not in policy:
        raise ValueError("verdict_policy missing 'min_layer_for_pass'.")
    if policy["min_layer_for_pass"] not in LAYER_RANK:
        raise ValueError(
            f"Invalid min_layer_for_pass: '{policy['min_layer_for_pass']}'. "
            f"Must be one of: {list(LAYER_RANK.keys())}"
        )

    # Validate witnesses
    witness_ids = set()
    for w in witnesses:
        if not isinstance(w, dict):
            raise ValueError("Each witness must be a dictionary.")
        for field in ("id", "layer", "requirement", "pass_when"):
            if field not in w:
                raise ValueError(f"Witness missing required field: '{field}'.")
        if w["id"] in witness_ids:
            raise ValueError(f"Duplicate witness ID: '{w['id']}'.")
        witness_ids.add(w["id"])
        if w["layer"] not in LAYER_RANK:
            raise ValueError(
                f"Witness '{w['id']}' has invalid layer '{w['layer']}'. "
                f"Must be one of: {list(LAYER_RANK.keys())}"
            )
        if not isinstance(w.get("pass_when"), dict):
            raise ValueError(f"Witness '{w['id']}': 'pass_when' must be a dictionary.")

    # Validate traceability_matrix
    matrix = contract.get("traceability_matrix", {})
    if not isinstance(matrix, dict):
        raise ValueError("traceability_matrix must be a dictionary.")

    covered = set(contract.get("requirements_covered", []))
    matrix_reqs = set(matrix.keys())
    missing_in_matrix = covered - matrix_reqs
    if missing_in_matrix:
        raise ValueError(
            f"Requirements missing from traceability_matrix: {missing_in_matrix}"
        )

    for req, w_ids in matrix.items():
        if not isinstance(w_ids, list):
            raise ValueError(
                f"traceability_matrix['{req}'] must be a list of witness IDs."
            )
        for w_id in w_ids:
            if w_id not in witness_ids:
                raise ValueError(
                    f"traceability_matrix references unknown witness ID: '{w_id}'"
                )

    # Validate that every requirement has at least one witness
    for req in covered:
        if not matrix.get(req):
            raise ValueError(
                f"Requirement '{req}' has no witnesses in traceability_matrix."
            )


def _parse_junit_root(captured: dict) -> ET.Element | None:
    """Finds and parses the JUnit XML root from captured evidence strings."""
    for key, val in captured.items():
        if key.endswith(".xml") and isinstance(val, str) and val != "[ARTIFACT NOT FOUND]":
            try:
                # Parse directly from the captured string memory — no disk I/O
                return ET.fromstring(val)
            except ET.ParseError:
                return None
    return None

def _strip_namespace(tag: str) -> str:
    """Removes XML namespace if present (e.g., {http://x}testsuite -> testsuite)"""
    if '}' in tag:
        return tag.split('}', 1)[1]
    return tag

def parse_junit_failures(captured: dict, project_dir: Path) -> int | None:
    """Extracts the total number of failures from the JUnit XML root."""
    root = _parse_junit_root(captured)
    if root is None:
        return None
    
    # Handle cases where pytest might wrap things in a <testsuites> root
    if _strip_namespace(root.tag) == "testsuites":
        # Find the first child testsuite
        for child in root:
            if _strip_namespace(child.tag) == "testsuite":
                root = child
                break
        else:
            return None
            
    failures_str = root.get("failures", "0")
    try:
        return int(failures_str)
    except ValueError:
        return None

def parse_junit_errors(captured: dict, project_dir: Path) -> int | None:
    """Extracts the total number of errors from the JUnit XML root."""
    root = _parse_junit_root(captured)
    if root is None:
        return None
        
    if _strip_namespace(root.tag) == "testsuites":
        for child in root:
            if _strip_namespace(child.tag) == "testsuite":
                root = child
                break
        else:
            return None
            
    errors_str = root.get("errors", "0")
    try:
        return int(errors_str)
    except ValueError:
        return None


def parse_mutmut_score(captured: dict, project_dir: Path) -> Optional[float]:
    """Implements mutation score parsing for L8 witnesses."""
    for key, val in captured.items():
        if "mutmut" in key and key.endswith(".json") and isinstance(val, str):
            try:
                data = json.loads(val)
                if "total" in data and "killed" in data and data["total"] > 0:
                    return (data["killed"] / data["total"]) * 100.0
            except Exception:
                pass

    stdout = captured.get("stdout", "")
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", stdout)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            pass
    return None


def evaluate_pass_when(spec: dict, captured: dict, project_dir: Path) -> tuple[str, dict]:
    ev = {}
    satisfied_all = True
    for key, expected in spec.items():
        ok = False
        actual = None
        if key == "exit_code":
            actual = captured.get("exit_code")
            ok = (actual == expected)
        elif key == "stdout_contains":
            actual = captured.get("stdout", "")
            ok = expected in actual
        elif key == "stdout_not_contains":
            actual = captured.get("stdout", "")
            ok = expected not in actual
        elif key == "stderr_not_contains":
            actual = captured.get("stderr", "")
            ok = expected not in actual
        elif key == "junit_failures":
            actual = parse_junit_failures(captured, project_dir)
            ok = (actual is not None and actual <= expected)
            captured[key] = actual
        elif key == "junit_errors":
            actual = parse_junit_errors(captured, project_dir)
            ok = (actual is not None and actual <= expected)
            captured[key] = actual
        elif key == "mutation_score_gte":
            actual = parse_mutmut_score(captured, project_dir)
            ok = (actual is not None and actual >= expected)
            captured[key] = actual
        else:
            ok = False  # unknown predicate → fail safe

        ev[key] = {"expected": expected, "actual": actual, "satisfied": ok}
        satisfied_all = satisfied_all and ok
    return ("PASS" if satisfied_all else "FAIL"), ev


def _build_minimal_env(base_env: dict, witness_env: dict) -> dict:
    """
    FIX: Build a minimal hermetic environment instead of inheriting full host env.
    Only propagate essential variables plus DVA-controlled ones.
    """
    minimal = {
        "PATH": base_env.get("PATH", "/usr/bin:/bin"),
        "HOME": base_env.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
    }
    # Add DVA-specific env vars from contract
    minimal.update(witness_env)
    return minimal


def run_witness(witness: dict, project_dir: Path, env: dict) -> dict:
    cmd = witness.get("command")
    if cmd:
        full_cmd = cmd
    else:
        prog = witness.get("program", "")
        args = " ".join(f'"{a}"' if " " in a else a for a in witness.get("args", []))
        full_cmd = f"python {prog} {args}" if prog.endswith(".py") else f"{prog} {args}"

    # FIX: Comprehensive Hermetic Execution with minimal env
    run_env = _build_minimal_env(os.environ, env.get("env_vars", {}))

    if env.get("seed") is not None:
        run_env["PYTHONHASHSEED"] = str(env["seed"])

    freeze_time = env.get("freeze_time")
    if freeze_time:
        run_env["MOCK_CURRENT_TIME"] = freeze_time
        if shutil.which("faketime"):
            full_cmd = f"faketime '{freeze_time}' {full_cmd}"
        else:
            print("  [WARN] faketime not installed; time freezing relies on application reading MOCK_CURRENT_TIME")

    network_config = env.get("network")
    if isinstance(network_config, dict):
        mode = network_config.get("mode", "")
        if mode == "blocked_except":
            run_env["HTTPX_OFFLINE"] = "1"
            run_env["NO_NETWORK"] = "1"
            allowed = network_config.get("hosts", [])
            if allowed:
                run_env["ALLOWED_HOSTS"] = ",".join(allowed)
    elif isinstance(network_config, str) and network_config == "blocked":
        run_env["HTTPX_OFFLINE"] = "1"
        run_env["NO_NETWORK"] = "1"

    print(f"\n  [Witness {witness['id']}] Running: {full_cmd}")

    try:
        result = subprocess.run(
            full_cmd, shell=True, cwd=str(project_dir),
            capture_output=True, text=True, timeout=300, env=run_env,
        )
        captured = {
            "exit_code": result.returncode, "stdout": result.stdout,
            "stderr": result.stderr, "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        captured = {
            "exit_code": None, "stdout": "", "stderr": "TIMEOUT", "timed_out": True,
        }

    for art in witness.get("evidence_capture", []):
        if art in ("exit_code", "stdout", "stderr"):
            continue
        p = project_dir / art
        try:
            captured[art] = p.read_text(encoding="utf-8") if p.exists() else "[ARTIFACT NOT FOUND]"
        except Exception:
            captured[art] = "[ARTIFACT READ ERROR]"

    outcome, evaluation = evaluate_pass_when(witness["pass_when"], captured, project_dir)
    return {
        "witness_id": witness["id"], "layer": witness["layer"],
        "requirement": witness["requirement"], "outcome": outcome,
        "predicate_evaluation": evaluation,
        "evidence": {k: captured[k] for k in witness.get("evidence_capture", ["exit_code", "stdout", "stderr"])},
    }


def collect_coverage(project_dir: Path, contract: dict) -> dict:
    cov_file = project_dir / "coverage.json"
    if cov_file.exists():
        try:
            data = json.loads(cov_file.read_text(encoding="utf-8"))
            totals = data.get("totals", {})
            lines = totals.get("percent_covered", 0)
            branches = totals.get("branches_percent_covered", lines)

            global_floor = contract.get("coverage_floors", {"lines": 0, "branches": 0})
            met = (
                lines >= global_floor.get("lines", 0) and
                branches >= global_floor.get("branches", 0)
            )
            return {"global": {"lines": lines, "branches": branches, "floor_met": met}}
        except Exception:
            pass
    return {"global": {"lines": 0, "branches": 0, "floor_met": False}}


def compute_verdict(contract: dict, witness_results: list, coverage: dict) -> dict:
    policy = contract["verdict_policy"]
    env = contract["environment"]
    all_pass = all(w["outcome"] == "PASS" for w in witness_results)

    # FIX: Enforce Traceability Matrix strictly
    matrix = contract.get("traceability_matrix", {})
    untraced = set()
    passed_witness_ids = {w["witness_id"] for w in witness_results if w["outcome"] == "PASS"}

    for req, required_witness_ids in matrix.items():
        if not any(w_id in passed_witness_ids for w_id in required_witness_ids):
            untraced.add(req)

    trace_ok = len(untraced) == 0

    layers_passed = [w["layer"] for w in witness_results if w["outcome"] == "PASS"]
    highest = max(layers_passed, key=lambda l: LAYER_RANK[l]) if layers_passed else None
    floor_ok = (
        highest is not None and
        LAYER_RANK[highest] >= LAYER_RANK[policy["min_layer_for_pass"]]
    )

    coverage_ok = all(c.get("floor_met", False) for c in coverage.values())
    determinism_ok = env.get("seed") is not None

    verdict = "PASS" if (all_pass and trace_ok and floor_ok and coverage_ok and determinism_ok) else "FAIL"

    reason_parts = []
    if not all_pass:
        reason_parts.append(
            f"FAILING_WITNESSES={[w['witness_id'] for w in witness_results if w['outcome'] != 'PASS']}"
        )
    if not trace_ok:
        reason_parts.append(f"UNTRACED_REQUIREMENTS={sorted(untraced)}")
    if not floor_ok:
        reason_parts.append(
            f"LAYER_FLOOR_NOT_MET(highest={highest}, required={policy['min_layer_for_pass']})"
        )
    if not coverage_ok:
        reason_parts.append("COVERAGE_FLOOR_NOT_MET")
    if not determinism_ok:
        reason_parts.append("NON_DETERMINISTIC_RUN")

    return {
        "verdict": verdict,
        "verdict_reason": "; ".join(reason_parts) if reason_parts else "ALL_PREDICATES_SATISFIED",
        "layers_reached": sorted(set(w["layer"] for w in witness_results), key=lambda l: LAYER_RANK[l]),
        "layers_passed": sorted(layers_passed, key=lambda l: LAYER_RANK[l]),
        "highest_layer_passed": highest,
        "witness_results": witness_results,
        "traceability_gaps": sorted(untraced),
        "coverage": coverage,
        "deterministic": determinism_ok,
        "lm_diagnosis": None,
    }


def verify_checkpoint(contract: dict, project_dir: Path) -> dict:
    env = contract["environment"]
    results = []
    witnesses_by_layer = sorted(contract["witnesses"], key=lambda w: LAYER_RANK[w["layer"]])

    for w in witnesses_by_layer:
        r = run_witness(w, project_dir, env)
        results.append(r)
        if r["outcome"] == "FAIL":
            same_layer_remaining = [
                x for x in witnesses_by_layer
                if LAYER_RANK[x["layer"]] == LAYER_RANK[w["layer"]] and x["id"] != w["id"]
            ]
            for x in same_layer_remaining:
                results.append(run_witness(x, project_dir, env))
            break

    coverage = collect_coverage(project_dir, contract)
    return compute_verdict(contract, results, coverage)


# ── Payload export & verdict collection ───────────────────────────────────
def validate_step_schema(step: dict) -> None:
    """Strict schema validation for execution steps."""
    if not isinstance(step, dict):
        raise ValueError("Step must be a dictionary.")
    if "action" not in step:
        raise ValueError("Step missing 'action' key.")
    action = step["action"]
    if action in ("write_file", "edit_file"):
        if "path" not in step or "spec" not in step:
            raise ValueError(f"Step action '{action}' requires 'path' and 'spec'.")
    elif action == "run_command":
        if "command" not in step and "spec" not in step:
            raise ValueError("Step action 'run_command' requires 'command' or 'spec'.")
    else:
        raise ValueError(f"Unknown step action: '{action}'")


def validate_correction(raw_correction: dict) -> dict:
    """Sanitizes and validates LM correction payloads."""
    allowed_root_keys = {"correction_step", "explanation", "lm_notes"}
    if not isinstance(raw_correction, dict):
        raise ValueError("Correction payload must be a JSON object.")
    for key in raw_correction.keys():
        if key not in allowed_root_keys:
            raise ValueError(f"Disallowed key in LM response: '{key}'. Allowed: {allowed_root_keys}")
    if "correction_step" not in raw_correction:
        raise ValueError("LM response missing 'correction_step' key.")
    step = raw_correction["correction_step"]
    validate_step_schema(step)
    return step


def validate_escalation(raw: dict) -> dict:
    """FIX: Separate validator for escalation responses."""
    allowed_keys = {"escalation_status", "replacement_step", "steps", "explanation"}
    if not isinstance(raw, dict):
        raise ValueError("Escalation payload must be a JSON object.")
    for key in raw.keys():
        if key not in allowed_keys:
            raise ValueError(f"Disallowed key in escalation response: '{key}'. Allowed: {allowed_keys}")

    status = raw.get("escalation_status")
    if status not in ("replan", "replan_full", "abort"):
        raise ValueError(
            f"Invalid escalation_status: '{status}'. Must be 'replan', 'replan_full', or 'abort'."
        )

    if status == "replan":
        if "replacement_step" not in raw:
            raise ValueError("escalation_status='replan' requires 'replacement_step'.")
        validate_step_schema(raw["replacement_step"])
    elif status == "replan_full":
        if "steps" not in raw or not isinstance(raw["steps"], list):
            raise ValueError("escalation_status='replan_full' requires 'steps' list.")
        for s in raw["steps"]:
            validate_step_schema(s)

    return raw


def _parse_pasted_json(raw_text: str) -> dict:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1:
        text = text[first_brace:last_brace + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON provided: {e}")


def collect_pasted_verdict(prompt_type: str) -> dict:
    print(f"\nPaste the reviewer's {prompt_type} JSON verdict below. End input with a single line: END")
    lines = []
    try:
        while True:
            line = input()
            if line.strip() == "END":
                break
            lines.append(line)
    except EOFError:
        raise ValueError("Input stream closed before 'END' marker. No verdict received.")
    return _parse_pasted_json("\n".join(lines))


def export_escalation_payload(step: dict, escalation_text: str, state: dict, plan: dict, project_dir: Path) -> Path:
    prompts_dir = _ensure_prompts_dir(project_dir)
    print("\n" + "!" * 70)
    print(f"ESCALATION — step {step.get('step_id', '?')} could not be completed by executor")
    payload = {
        "type": "escalation", "original_plan": plan, "failed_step": step,
        "steps_so_far": state["log"], "executor_escalation_report": escalation_text,
    }
    filepath = prompts_dir / f"escalation_step_{step.get('step_id', '?')}.json"
    filepath.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"  File: {filepath}\n  Paste to reviewer to replan.")
    return filepath


def export_recovery_payload(step: dict, result: dict, project_dir: Path, global_context: dict) -> Path:
    prompts_dir = _ensure_prompts_dir(project_dir)
    fcode = []
    for path in project_dir.rglob("*.py"):
        if any(ignored in path.parts for ignored in FCODE_IGNORE_DIRS):
            continue
        try:
            fcode.append(f"--- {path.relative_to(project_dir)} ---\n{path.read_text(encoding='utf-8')}\n")
        except Exception:
            pass
    prompt = f"""We encountered an issue while executing a step in the automated pipeline.
[STRICT GUIDELINES] Provide ONLY a "correction_step" JSON object. Do not generate full files.
[ERROR DETAILS]
Command: {result['command']}
Exit Code: {result['exit_code']}
Stdout: {result['stdout']}
Stderr: {result['stderr']}
[PROJECT SOURCE CODE]
{"".join(fcode)}
"""
    filepath = prompts_dir / f"recovery_step_{step.get('step_id', '?')}.txt"
    filepath.write_text(prompt, encoding="utf-8")
    return filepath


def launch_recovery_option(step: dict, result: dict, project_dir: Path, state: dict, global_context: dict, plan: dict) -> None:
    filepath = export_recovery_payload(step, result, project_dir, global_context)
    print("\n" + "#" * 70)
    print(f"RECOVERY OPTION TRIGGERED (Prompt exported to {filepath})")
    try:
        raw_correction = collect_pasted_verdict("recovery")
        correction = validate_correction(raw_correction)
        print("\n>>> Executing recovery correction step...")
        run_one_step(correction, global_context, project_dir, state, plan, timeout=300, max_retries=1)
    except ValueError as e:
        print(f"\n!!! INVALID RECOVERY CORRECTION: {e} — HALTING.")
        raise SystemExit(1)


# ── Step execution & DVA Checkpoints ─────────────────────────────────────
def handle_checkpoint(checkpoint: dict, step: dict, state: dict, plan: dict,
                      project_dir: Path, state_path: Path, global_context: dict) -> bool:
    """Returns True if checkpoint passed, False if exhausted/failed (halts execution)."""
    contract = checkpoint["verification_contract"]
    rounds = 0
    max_rounds = checkpoint.get("on_failure", {}).get("max_correction_rounds", 3)

    while True:
        print(f"\n{'#' * 70}\nCHECKPOINT EVALUATION (Round {rounds})\n{'#' * 70}")
        verdict = verify_checkpoint(contract, project_dir)
        state["checkpoint_log"].append(
            {"after_step_id": step.get("step_id"), "round": rounds, "verdict": verdict}
        )
        save_state(state_path, state)

        if verdict["verdict"] == "PASS":
            print("\n>>> CHECKPOINT PASSED — deterministic verdict.")
            return True

        print(f"\n>>> CHECKPOINT FAILED (round {rounds}) — {verdict['verdict_reason']}")

        if rounds >= max_rounds:
            print(f"\n!!! EXHAUSTED {max_rounds} CORRECTION ROUNDS — HALTING EXECUTION.")
            return False

        diagnosis_payload = {
            "type": "verification_failure",
            "failing_witnesses": [w for w in verdict["witness_results"] if w["outcome"] != "PASS"],
            "traceability_gaps": verdict["traceability_gaps"],
            "coverage_report": verdict["coverage"],
            "step_history": state["log"],
            "global_context": global_context,
            "lm_role": (
                "You may ONLY propose a single correction_step that targets the "
                "failing predicates. Do NOT assert the project is correct. Do NOT "
                "claim work is done. Your output is a correction_step JSON object; "
                "the verifier will re-run deterministically and decide."
            )
        }

        prompts_dir = _ensure_prompts_dir(project_dir)
        diag_path = prompts_dir / f"diagnosis_step_{step.get('step_id', '?')}_rd{rounds}.json"
        diag_path.write_text(json.dumps(diagnosis_payload, indent=2), encoding="utf-8")

        print(f"\n[EVIDENCE BUNDLE EXPORTED TO: {diag_path}]")
        try:
            raw_correction = collect_pasted_verdict("diagnosis")
            correction = validate_correction(raw_correction)
        except ValueError as e:
            print(f"\n!!! LM PROVIDED INVALID CORRECTION: {e} — HALTING.")
            return False

        rounds += 1
        print("\n>>> Executing diagnostic correction step...")
        run_one_step(correction, global_context, project_dir, state, plan, timeout=300, max_retries=1)
        save_state(state_path, state)


def run_one_step(step: dict, global_context: dict, project_dir: Path,
                 state: dict, plan: dict, *, timeout: int = 300, max_retries: int = 2) -> None:
    validate_step_schema(step)  # Enforce schema before execution

    if step.get("action") == "run_command":
        print_step(step, global_context)
        cmd = step.get("command") or step.get("spec", "")
        result = execute_command(cmd, project_dir)
        print_command_result(result)
        state["log"].append({
            "step_id": step.get("step_id", "recovery"), "action": step["action"],
            "path": step.get("path"), "command": step.get("command"),
            "spec": step.get("spec"), "command_result": result,
        })
        if result["timed_out"] or result["exit_code"] != 0:
            launch_recovery_option(step, result, project_dir, state, global_context, plan)
        return

    print_step(step, global_context)
    status = "blocked"
    result = None

    for attempt in range(1, max_retries + 1):
        result = run_opencode_step(step, global_context, project_dir, timeout)
        print_command_result(result)
        status = auto_detect_status(result, step, project_dir)
        if status == "done" or status == "escalate":
            break
        if attempt < max_retries:
            print(f"   >>> Step blocked, retrying ({attempt}/{max_retries})...")

    state["log"].append({
        "step_id": step.get("step_id", "recovery"), "action": step["action"],
        "path": step.get("path"), "command": step.get("command"),
        "spec": step.get("spec"), "opencode_result": result, "executor_status": status,
    })

    if status == "blocked":
        launch_recovery_option(step, result, project_dir, state, global_context, plan)


# ── Main loop ──────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Fledge Orchestrator DVA")
    parser.add_argument("plan_file", help="Path to the plan.json file")
    parser.add_argument("--project-dir", default=".", help="Project directory")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--max-retries", type=int, default=2)
    args = parser.parse_args()

    # FIX: Move opencode check into main() so --help works without it
    global OPENCODE_BIN
    opencode_bin = shutil.which("opencode")
    if not opencode_bin:
        print("FATAL: 'opencode' not found in PATH.", file=sys.stderr)
        print("Install it and ensure it's available, then re-run.", file=sys.stderr)
        raise SystemExit(1)
    OPENCODE_BIN = opencode_bin

    plan_path = Path(args.plan_file)
    project_dir = Path(args.project_dir).resolve()
    state_path = plan_path.with_suffix(".state.json")
    project_dir.mkdir(parents=True, exist_ok=True)

    plan = load_json(plan_path)
    state = load_state(state_path)
    steps = plan.get("steps", [])
    global_context = plan.get("global_context", {})

    print(f"\n{'=' * 70}\nFLEDGE ORCHESTRATOR DVA (BULLETPROOF v3)\n{'=' * 70}")

    if state.get("pending_correction"):
        print("\n>>> Resuming pending CORRECTION step from last failure.")
        try:
            validate_step_schema(state["pending_correction"])
            run_one_step(
                state["pending_correction"], global_context, project_dir,
                state, plan, timeout=args.timeout, max_retries=1
            )
        except ValueError as e:
            print(f"\n!!! INVALID pending_correction in state file: {e} — HALTING.")
            raise SystemExit(1)
        state["pending_correction"] = None
        save_state(state_path, state)

    while state["next_index"] < len(steps):
        step = steps[state["next_index"]]
        step_label = step.get('path') or step.get('command') or step.get('spec', '')[:60]
        print(
            f"\n{'━' * 70}\n"
            f"  STEP {step.get('step_id', '?')} / {len(steps)}  —  {step['action'].upper()}"
            f"  ({step_label})\n"
            f"{'━' * 70}"
        )

        run_one_step(
            step, global_context, project_dir, state, plan,
            timeout=args.timeout, max_retries=args.max_retries
        )
        state["next_index"] += 1
        save_state(state_path, state)

        if (
            step["action"] in ("write_file", "edit_file")
            and state["log"][-1].get("executor_status") == "escalate"
        ):
            esc_txt = state["log"][-1].get("opencode_result", {}).get("stdout", "")
            export_escalation_payload(step, esc_txt, state, plan, project_dir)
            try:
                raw_verdict = collect_pasted_verdict("escalation")
                verdict = validate_escalation(raw_verdict)
            except ValueError as e:
                print(f"\n!!! INVALID ESCALATION VERDICT: {e} — HALTING.")
                raise SystemExit(1)

            if verdict["escalation_status"] == "replan":
                run_one_step(
                    verdict["replacement_step"], global_context, project_dir,
                    state, plan, timeout=args.timeout, max_retries=1
                )
            elif verdict["escalation_status"] == "replan_full":
                plan["steps"] = plan["steps"][:state["next_index"]] + verdict.get("steps", [])
                # FIX: Persist replanned steps to disk
                plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
            elif verdict["escalation_status"] == "abort":
                print("\n!!! ESCALATION ABORTED — HALTING.")
                raise SystemExit(1)

            save_state(state_path, state)
            continue

        for cp in plan.get("checkpoints", []):
            if cp.get("after_step_id") == step.get("step_id"):
                try:
                    validate_contract(cp["verification_contract"])
                except ValueError as e:
                    print(f"\n!!! CONTRACT VALIDATION FAILED: {e} — HALTING.")
                    raise SystemExit(1)

                passed = handle_checkpoint(
                    cp, step, state, plan, project_dir, state_path, global_context
                )
                if not passed:
                    print("\n!!! CHECKPOINT FAILED — HALTING ORCHESTRATOR.")
                    raise SystemExit(1)

    print(f"\n{'=' * 70}\n  ALL {len(steps)} STEPS COMPLETE & VERIFIED\n{'=' * 70}")


if __name__ == "__main__":
    main()