"""
orchestrator.py — Fledge Automated Plan Executor (clean rewrite)

Drives opencode (CLI coding agent) through a structured plan.json, step by step.
- write_file / edit_file steps → sent to opencode as prompts (automated via subprocess)
- run_command steps → executed directly via subprocess (no LLM needed)
- Checkpoints and escalations → payloads exported to files for human-in-the-loop
  review by a larger model

Naming history (for anyone reading older code/docs):
    "Ornith"   → now called "executor" (the local model running inside opencode)
    "Kimi"     → now called "reviewer" (the larger model used for checkpoints/escalations)
    "opencode" → unchanged (the CLI tool that wraps the executor)

State persists to <plan>.state.json so you can stop/resume mid-pipeline.

Usage:
    python orchestrator.py plan.json [--project-dir ./my_project] [--timeout 300] [--max-retries 2]
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

# ── Configuration ──────────────────────────────────────────────────────────

OPENCODE_BIN = shutil.which("opencode")
if not OPENCODE_BIN:
    print("FATAL: 'opencode' not found in PATH.", file=sys.stderr)
    print("Install it and ensure it's available, then re-run.", file=sys.stderr)
    raise SystemExit(1)

# Directories to skip when collecting project source for recovery payloads
FCODE_IGNORE_DIRS = {
    ".git", "venv", "env", "__pycache__", ".pytest_cache", "node_modules",
    "test1", "test2", "test3", "test4", "archive", "prompts",
}


# ── JSON / State helpers ──────────────────────────────────────────────────

def load_json(path: Path) -> dict:
    """Load a plan JSON file, tolerating markdown fences and preamble text."""
    raw = path.read_text(encoding="utf-8")

    text = raw.strip()
    # Strip markdown code fences if present
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)

    # Extract the outermost JSON object
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace == -1 or last_brace == -1 or last_brace < first_brace:
        print("\n!! No valid JSON object boundaries found in the plan file.")
        print("   The file may be empty, or contain only preamble/explanation text.")
        raise SystemExit(1)
    text = text[first_brace:last_brace + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        print("\n!! JSON parse failed. Pinpointing the exact break location:\n")
        line_no = e.lineno
        col_no = e.colno
        lines = text.splitlines()
        start = max(0, line_no - 4)
        end = min(len(lines), line_no + 3)
        for i in range(start, end):
            marker = ">>" if (i + 1) == line_no else "  "
            print(f"{marker} {i + 1:5d} | {lines[i]}")
            if (i + 1) == line_no:
                print("        " + " " * (col_no - 1) + "^-- error here: " + e.msg)
        print(f"\nFull error: {e}")
        print("\nMost common cause: a multi-line code block or quote inside a 'spec' field")
        print("that wasn't escaped (literal newline instead of \\n, or a literal \" instead")
        print("of \\\"). Fix the snippet shown above in your plan file and re-run.")
        raise SystemExit(1)


def load_state(state_path: Path) -> dict:
    """Load execution state from disk, or create initial state."""
    if state_path.exists():
        return json.loads(state_path.read_text(encoding="utf-8"))
    return {"log": [], "next_index": 0, "pending_correction": None, "checkpoint_log": []}


def save_state(state_path: Path, state: dict) -> None:
    """Persist execution state to disk."""
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


# ── Direct command execution ──────────────────────────────────────────────

def execute_command(command: str, project_dir: Path, timeout_seconds: int = 120) -> dict:
    """Run a shell command directly in project_dir. Returns structured result."""
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        return {
            "command": command,
            "exit_code": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "command": command,
            "exit_code": None,
            "stdout": e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""),
            "stderr": e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""),
            "timed_out": True,
        }


def print_command_result(result: dict) -> None:
    """Pretty-print a command execution result."""
    print("\n" + "-" * 70)
    status = "TIMED OUT" if result["timed_out"] else f"exit code {result['exit_code']}"
    print(f"COMMAND EXECUTED ({status}): {result['command']}")
    if result["stdout"]:
        print("\n[STDOUT]")
        # Truncate very long output to keep terminal readable
        stdout = result["stdout"]
        if len(stdout) > 5000:
            print(stdout[:2500])
            print(f"\n  ... ({len(stdout) - 5000} chars truncated) ...\n")
            print(stdout[-2500:])
        else:
            print(stdout)
    if result["stderr"]:
        print("\n[STDERR]")
        stderr = result["stderr"]
        if len(stderr) > 3000:
            print(stderr[:1500])
            print(f"\n  ... ({len(stderr) - 3000} chars truncated) ...\n")
            print(stderr[-1500:])
        else:
            print(stderr)
    print("-" * 70)


# ── Prompt building ───────────────────────────────────────────────────────

def build_executor_prompt(step: dict, global_context: dict) -> str:
    """Build the prompt text to send to opencode for a given step."""
    action = step["action"]
    lines = []
    lines.append(f"[STEP {step['step_id']} — {action.upper()}]")
    lines.append("")
    lines.append("Global context for this project:")
    lines.append(json.dumps(global_context, indent=2))
    lines.append("")

    if action == "write_file":
        lines.append(f"Create file EXACTLY at this path: {step['path']}")
        lines.append("CRITICAL: Write the file to the exact path specified above. Do not wrap it in any new project subdirectories (even if mentioned in global context).")
        lines.append("")
        lines.append("Spec — generate the full file content per this and write it to disk:")
        lines.append(step["spec"])
        lines.append("")
        lines.append(f"Expected outcome: {step.get('expected_output', '')}")

    elif action == "edit_file":
        lines.append(f"Edit existing file: {step['path']}")
        lines.append("Read the current file content first, then apply this change:")
        lines.append(step["spec"])
        lines.append("")
        lines.append(f"Expected outcome: {step.get('expected_output', '')}")

    elif action == "run_command":
        lines.append(f"Run this exact command:")
        lines.append(f"    {step['command']}")
        lines.append("")
        lines.append(f"Expected outcome: {step.get('expected_output', '')}")

    else:
        lines.append(f"[Unrecognized action type: {action} — check the plan JSON]")

    return "\n".join(lines)


def print_step(step: dict, global_context: dict) -> None:
    """Display the step prompt being sent to the executor."""
    print("\n" + "=" * 70)
    print("ORCHESTRATOR — SENDING TO EXECUTOR")
    print("=" * 70)
    prompt = build_executor_prompt(step, global_context)
    # Show a truncated version for readability; full prompt goes to opencode
    if len(prompt) > 2000:
        print(prompt[:1000])
        print(f"\n  ... ({len(prompt) - 2000} chars of spec omitted for display) ...\n")
        print(prompt[-1000:])
    else:
        print(prompt)
    print("=" * 70)


# ── opencode automation ───────────────────────────────────────────────────

def run_opencode_step(step: dict, global_context: dict, project_dir: Path,
                      timeout: int) -> dict:
    """Execute a write_file or edit_file step via opencode subprocess."""
    prompt = build_executor_prompt(step, global_context)

    # Write prompt to a temp file for debugging and bypassing CLI length limits
    prompts_dir = _ensure_prompts_dir(project_dir)
    step_id = step.get("step_id", "unknown")
    temp_prompt_path = prompts_dir / f"temp_prompt_step_{step_id}.txt"
    temp_prompt_path.write_text(prompt, encoding="utf-8")

    # Use shell pipe to send file contents to stdin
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
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": False,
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
    """Heuristic: does the model output indicate it cannot complete the task?"""
    if not stdout:
        return False
    keywords = [
        "escalate", "exhausted", "refuse", "cannot complete",
        "hit limit", "unable to comply", "giving up", "i cannot",
        "beyond my capabilities", "not possible",
    ]
    lower_stdout = stdout.lower()
    # Check raw text first (handles both JSON and plain text output)
    if any(kw in lower_stdout for kw in keywords):
        return True
    # Also try parsing as JSON lines
    for line in stdout.strip().splitlines():
        try:
            event = json.loads(line)
            text = event.get("content", "") or event.get("text", "") or event.get("message", "")
            if text and any(kw in text.lower() for kw in keywords):
                return True
        except (json.JSONDecodeError, AttributeError):
            pass
    return False


def auto_detect_status(result: dict, step: dict, project_dir: Path) -> str:
    """Determine step status from opencode result + filesystem verification.

    Returns one of: "done", "blocked", "escalate"
    """
    if result["timed_out"]:
        print("  -> opencode timed out")
        return "blocked"

    if result["exit_code"] != 0:
        print(f"  -> opencode exited with code {result['exit_code']}")
        if _output_suggests_escalation(result.get("stdout", "")):
            return "escalate"
        return "blocked"

    # Exit code 0 — verify the expected outcome actually happened on disk
    if step["action"] in ("write_file", "edit_file"):
        target = project_dir / step["path"]
        if target.exists():
            size = target.stat().st_size
            print(f"  -> verified: {step['path']} exists on disk ({size} bytes)")
            if size == 0:
                print(f"  -> WARNING: file exists but is empty (0 bytes)")
                return "blocked"
            return "done"
        else:
            # Clever auto-fix: LLM might have created the file in a subdirectory (e.g. wrapped in a project folder)
            filename = Path(step["path"]).name
            found = []
            for p in project_dir.rglob(filename):
                if not any(ignored in p.parts for ignored in FCODE_IGNORE_DIRS):
                    found.append(p)
            
            if found:
                # Sort by modification time to get the one most likely just created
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
                
                size = target.stat().st_size
                print(f"  -> verified: {step['path']} exists on disk ({size} bytes) after auto-fix")
                if size == 0:
                    print(f"  -> WARNING: file exists but is empty (0 bytes)")
                    return "blocked"
                return "done"

            print(f"  -> expected file {step['path']} NOT found anywhere on disk")
            if _output_suggests_escalation(result.get("stdout", "")):
                return "escalate"
            return "blocked"

    return "done"


# ── Payload export (checkpoint / escalation / recovery) ───────────────────

def _ensure_prompts_dir(project_dir: Path) -> Path:
    """Create and return the prompts/ subdirectory for exported payloads."""
    prompts_dir = project_dir / "prompts"
    prompts_dir.mkdir(exist_ok=True)
    return prompts_dir


def export_checkpoint_payload(checkpoint: dict, state: dict, plan: dict,
                               project_dir: Path) -> Path:
    """Write checkpoint review payload to a file. Returns the file path."""
    prompts_dir = _ensure_prompts_dir(project_dir)

    print("\n" + "#" * 70)
    print(f"CHECKPOINT — after step {checkpoint['after_step_id']}")
    print("#" * 70)
    print("\n[REVIEW FOCUS]")
    print(checkpoint["review_focus"])
    print("\n[AUDIT INSTRUCTIONS]")
    print(checkpoint["audit_instructions"])

    # Read live file contents from disk
    live_files = {}
    for p in checkpoint.get("verify_paths", []):
        full = project_dir / p
        if full.exists():
            try:
                live_files[p] = full.read_text(encoding="utf-8")
            except Exception as e:
                live_files[p] = f"[ERROR READING FILE: {e}]"
        else:
            live_files[p] = "[FILE NOT FOUND ON DISK]"

    payload = {
        "type": "checkpoint",
        "checkpoint": checkpoint,
        "original_plan": plan,
        "steps_so_far": state["log"],
        "live_file_contents": live_files,
    }

    filename = f"checkpoint_after_step_{checkpoint['after_step_id']}.json"
    filepath = prompts_dir / filename
    filepath.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"\n[CHECKPOINT PAYLOAD EXPORTED]")
    print(f"  File: {filepath}")
    print(f"  Paste this file's contents to the reviewer model, along with the checkpoint re-invocation contract.")
    print("#" * 70)

    return filepath


def export_escalation_payload(step: dict, escalation_text: str, state: dict,
                               plan: dict, project_dir: Path) -> Path:
    """Write escalation payload to a file. Returns the file path."""
    prompts_dir = _ensure_prompts_dir(project_dir)

    print("\n" + "!" * 70)
    print(f"ESCALATION — step {step['step_id']} could not be completed by the executor")
    print("!" * 70)

    payload = {
        "type": "escalation",
        "original_plan": plan,
        "failed_step": step,
        "steps_so_far": state["log"],
        "executor_escalation_report": escalation_text,
    }

    filename = f"escalation_step_{step['step_id']}.json"
    filepath = prompts_dir / filename
    filepath.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"\n[ESCALATION PAYLOAD EXPORTED]")
    print(f"  File: {filepath}")
    print(f"  Paste this file's contents to the reviewer model — it will replan or replace this step.")
    print("!" * 70)

    return filepath


def export_recovery_payload(step: dict, result: dict, project_dir: Path,
                             global_context: dict) -> Path:
    """Write recovery prompt to a file for the larger model. Returns the file path."""
    prompts_dir = _ensure_prompts_dir(project_dir)

    # Collect project source code for context
    fcode = []
    for path in project_dir.rglob("*.py"):
        if any(ignored in path.parts for ignored in FCODE_IGNORE_DIRS):
            continue
        try:
            content = path.read_text(encoding="utf-8")
            fcode.append(f"--- {path.relative_to(project_dir)} ---\n{content}\n")
        except Exception:
            pass
    fcode_str = "\n".join(fcode)

    prompt = f"""We encountered an issue while executing a step in the automated pipeline.

[STRICT GUIDELINES]
- Provide ONLY the necessary corrections to fix the problem that just occurred.
- DO NOT generate code or outputs to build anything beyond what was already coded by the executor model. Your only job is to recover the current state.
- Output your response strictly as a JSON object representing a "correction_step" (same format as a single plan step: action, path, command, spec).

[ERROR DETAILS]
Command: {result['command']}
Timed Out: {result['timed_out']}
Exit Code: {result['exit_code']}
Stdout:
{result['stdout']}
Stderr:
{result['stderr']}

[PROJECT SOURCE CODE]
{fcode_str}

[GLOBAL CONTEXT]
{json.dumps(global_context, indent=2)}
"""

    step_id = step.get("step_id", "unknown")
    filename = f"recovery_step_{step_id}.txt"
    filepath = prompts_dir / filename
    filepath.write_text(prompt, encoding="utf-8")

    return filepath


# ── Verdict collection (human-in-the-loop) ────────────────────────────────

def _parse_pasted_json(raw_text: str) -> dict:
    """Parse JSON from pasted text, tolerating markdown fences and preamble."""
    text = raw_text.strip()
    # Strip code fences
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    # Extract JSON object
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1:
        text = text[first_brace:last_brace + 1]
    return json.loads(text)


def collect_reviewer_verdict(prompt_type: str = "checkpoint") -> dict:
    """Collect a JSON verdict pasted from the reviewer model.

    Args:
        prompt_type: "checkpoint" or "escalation" — used only in the user prompt.
    """
    print(f"\nPaste the reviewer's {prompt_type} JSON verdict below. End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)
    return _parse_pasted_json("\n".join(lines))


# ── Recovery flow ─────────────────────────────────────────────────────────

def launch_recovery_option(step: dict, result: dict, project_dir: Path,
                            state: dict, global_context: dict, plan: dict) -> None:
    """Export a recovery prompt for the larger model, collect and execute the fix."""
    filepath = export_recovery_payload(step, result, project_dir, global_context)

    print("\n" + "#" * 70)
    print("RECOVERY OPTION TRIGGERED")
    print("#" * 70)
    print(f"\n[RECOVERY PROMPT EXPORTED]")
    print(f"  File: {filepath}")
    print(f"  Paste this file's contents to the larger model.")
    print(f"  It will respond with a correction_step JSON.")
    print("#" * 70)

    print("\nPaste the larger model's recovery JSON step below. End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)

    try:
        correction = _parse_pasted_json("\n".join(lines))
        print("\n>>> Executing recovery correction step...")
        run_one_step(correction, global_context, project_dir, state, plan,
                     timeout=300, max_retries=1)
    except Exception as e:
        print(f"\n!! Failed to parse or execute recovery step: {e}")


# ── Checkpoint handling ───────────────────────────────────────────────────

def find_checkpoint_after(plan: dict, step_id) -> dict | None:
    """Find a checkpoint that triggers after the given step_id."""
    for cp in plan.get("checkpoints", []):
        if cp["after_step_id"] == step_id:
            return cp
    return None


def run_verify_command(verify_cmd: dict, project_dir: Path, state: dict) -> bool:
    """Run a verification command after a correction. Returns True if passed."""
    print(f"\n  -> auto-running verify_command after correction...")
    result = execute_command(verify_cmd["command"], project_dir)
    print_command_result(result)
    state["log"].append({
        "step_id": verify_cmd["step_id"],
        "action": "run_command",
        "command": verify_cmd["command"],
        "spec": None,
        "command_result": result,
    })
    passed = not result["timed_out"] and result["exit_code"] == 0
    if passed:
        print(f"\n>>> Verify command PASSED — correction confirmed working.")
    else:
        print(f"\n>>> Verify command FAILED — will re-send context to reviewer for another round.")
    return passed


def _apply_escalation_verdict(verdict: dict, state: dict, plan: dict,
                               project_dir: Path, state_path: Path,
                               global_context: dict, timeout: int) -> None:
    """Apply the reviewer's escalation decision (replan or replan_full)."""
    status = verdict.get("escalation_status")
    if status == "replan":
        replacement = verdict["replacement_step"]
        print(f"\n>>> Reviewer replanned step — executing replacement step {replacement['step_id']}")
        run_one_step(replacement, global_context, project_dir, state, plan,
                     timeout=timeout, max_retries=1)
        save_state(state_path, state)
        if "verify_command" in verdict:
            run_verify_command(verdict["verify_command"], project_dir, state)
            save_state(state_path, state)
    elif status == "replan_full":
        print("\n>>> Reviewer issued a FULL REPLAN from the failing step onward.")
        print("    Injecting new steps into the plan and continuing...")
        new_steps = verdict.get("steps", [])
        plan["steps"] = plan["steps"][:state["next_index"]] + new_steps
        save_state(state_path, state)
    else:
        print(f"\n!! Unknown escalation_status '{status}' — check the reviewer's response manually.")


def handle_checkpoint(checkpoint: dict, step: dict, state: dict, plan: dict,
                      project_dir: Path, state_path: Path, global_context: dict,
                      timeout: int) -> None:
    """Full checkpoint loop: audit → correct → verify → repeat until pass."""
    while True:
        export_checkpoint_payload(checkpoint, state, plan, project_dir)
        verdict = collect_reviewer_verdict("checkpoint")
        state["checkpoint_log"].append({"after_step_id": step["step_id"], "verdict": verdict})
        save_state(state_path, state)

        if verdict.get("checkpoint_status") == "pass":
            print(f"\n>>> Checkpoint PASSED: {verdict.get('notes', '')}")
            return

        print(f"\n>>> Checkpoint FAILED: {verdict.get('diagnosis')}")
        correction = verdict["correction_step"]
        run_one_step(correction, global_context, project_dir, state, plan,
                     timeout=timeout, max_retries=1)
        save_state(state_path, state)

        # Check if executor escalated on the correction itself
        last_status = state["log"][-1].get("executor_status", "unknown")
        if last_status == "escalate":
            escalation_text = state["log"][-1].get("opencode_result", {}).get("stdout", "[No output captured]")
            export_escalation_payload(correction, escalation_text, state, plan, project_dir)
            esc_verdict = collect_reviewer_verdict("escalation")
            _apply_escalation_verdict(esc_verdict, state, plan, project_dir,
                                      state_path, global_context, timeout)
            save_state(state_path, state)

        if "verify_command" in verdict:
            run_verify_command(verdict["verify_command"], project_dir, state)
            save_state(state_path, state)
        # Loop: re-audit checkpoint with updated live files and log.


# ── Core step execution ────────────────────────────────────────────────────

def run_one_step(step: dict, global_context: dict, project_dir: Path,
                 state: dict, plan: dict, *, timeout: int = 300,
                 max_retries: int = 2) -> None:
    """Execute a single plan step. Handles all three action types."""

    # ── run_command: execute directly, no LLM needed ──
    if step["action"] == "run_command":
        print_step(step, global_context)
        print("\n  -> executing command directly (no executor model needed)...")
        result = execute_command(step["command"], project_dir)
        print_command_result(result)

        state["log"].append({
            "step_id": step.get("step_id", "recovery"),
            "action": step["action"],
            "path": step.get("path"),
            "command": step.get("command"),
            "spec": step.get("spec"),
            "command_result": result,
        })

        if result["timed_out"] or result["exit_code"] != 0:
            if result["timed_out"]:
                print("\n  !! Command timed out.")
            else:
                print(f"\n  !! Command exited non-zero ({result['exit_code']}).")

            checkpoint = find_checkpoint_after(plan, step.get("step_id"))
            if checkpoint:
                print("  >>> Next step is a verification checkpoint. Will pass failure data to reviewer.")
            else:
                print("  >>> No verification step follows. Launching recovery option...")
                launch_recovery_option(step, result, project_dir, state, global_context, plan)

        return

    # ── write_file / edit_file: send to opencode with retry logic ──
    print_step(step, global_context)

    status = "blocked"
    result = None

    for attempt in range(1, max_retries + 1):
        print(f"\n  -> sending to executor via opencode (attempt {attempt}/{max_retries})...")

        result = run_opencode_step(step, global_context, project_dir, timeout)
        print_command_result(result)

        status = auto_detect_status(result, step, project_dir)
        print(f"\n  >>> Auto-detected status: {status}")

        if status == "done":
            break
        elif status == "escalate":
            break  # Don't retry on explicit escalation
        else:
            # status == "blocked" — retry if we have attempts left
            if attempt < max_retries:
                print(f"  >>> Step blocked, retrying ({attempt}/{max_retries})...")
            else:
                print(f"  >>> Step blocked after {max_retries} attempts.")

    state["log"].append({
        "step_id": step.get("step_id", "recovery"),
        "action": step["action"],
        "path": step.get("path"),
        "command": step.get("command"),
        "spec": step.get("spec"),
        "opencode_result": result,
        "executor_status": status,
    })

    # If still blocked after all retries, trigger recovery
    if status == "blocked":
        print("  >>> All retry attempts exhausted. Launching recovery option...")
        launch_recovery_option(step, result, project_dir, state, global_context, plan)


# ── Main loop ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Fledge Orchestrator — automated plan executor using opencode"
    )
    parser.add_argument("plan_file", help="Path to the plan.json file")
    parser.add_argument("--project-dir", default=".",
                        help="Directory where project files are created (default: current dir)")
    parser.add_argument("--timeout", type=int, default=300,
                        help="Timeout in seconds per opencode step (default: 300)")
    parser.add_argument("--max-retries", type=int, default=2,
                        help="Max retry attempts for blocked write/edit steps (default: 2)")
    args = parser.parse_args()

    plan_path = Path(args.plan_file)
    project_dir = Path(args.project_dir).resolve()
    state_path = plan_path.with_suffix(".state.json")
    timeout = args.timeout
    max_retries = args.max_retries

    # Ensure project directory exists
    project_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'=' * 70}")
    print(f"FLEDGE ORCHESTRATOR")
    print(f"{'=' * 70}")
    print(f"  Plan file:    {plan_path}")
    print(f"  Project dir:  {project_dir}")
    print(f"  State file:   {state_path}")
    print(f"  Timeout:      {timeout}s per step")
    print(f"  Max retries:  {max_retries}")
    print(f"  opencode:     {OPENCODE_BIN}")
    print(f"{'=' * 70}")

    plan = load_json(plan_path)
    state = load_state(state_path)
    steps = plan["steps"]
    global_context = plan["global_context"]

    print(f"\n  Loaded plan: {plan.get('project_name', '?')} — {len(steps)} steps, "
          f"{len(plan.get('checkpoints', []))} checkpoints")
    print(f"  Resuming from step index {state['next_index']}")

    # Resume pending correction if the script was interrupted mid-correction
    if state.get("pending_correction"):
        correction = state["pending_correction"]
        print("\n>>> Resuming with pending CORRECTION step from last checkpoint failure.")
        run_one_step(correction, global_context, project_dir, state, plan,
                     timeout=timeout, max_retries=1)
        state["pending_correction"] = None
        save_state(state_path, state)

    # ── Main step loop ──
    while state["next_index"] < len(steps):
        step = steps[state["next_index"]]
        step_id = step.get("step_id", state["next_index"])

        print(f"\n{'━' * 70}")
        print(f"  STEP {step_id} / {len(steps)}  —  {step['action'].upper()}"
              f"  {'(' + step.get('path', step.get('command', '')) + ')' }")
        print(f"{'━' * 70}")

        run_one_step(step, global_context, project_dir, state, plan,
                     timeout=timeout, max_retries=max_retries)
        state["next_index"] += 1
        save_state(state_path, state)

        # Handle escalation for write/edit steps
        if step["action"] in ("write_file", "edit_file"):
            last_status = state["log"][-1].get("executor_status", "unknown")

            if last_status == "escalate":
                escalation_text = state["log"][-1].get("opencode_result", {}).get(
                    "stdout", "[No executor output captured]"
                )
                export_escalation_payload(step, escalation_text, state, plan, project_dir)
                verdict = collect_reviewer_verdict("escalation")
                _apply_escalation_verdict(verdict, state, plan, project_dir,
                                          state_path, global_context, timeout)
                save_state(state_path, state)
                continue  # re-evaluate next_index after potential replan

        # Check for checkpoint after this step
        checkpoint = find_checkpoint_after(plan, step["step_id"])
        if checkpoint:
            handle_checkpoint(checkpoint, step, state, plan,
                              project_dir, state_path, global_context, timeout)

    print(f"\n{'=' * 70}")
    print(f"  ALL {len(steps)} STEPS COMPLETE")
    print(f"  Final state saved to: {state_path}")
    print(f"{'=' * 70}")


if __name__ == "__main__":
    main()
