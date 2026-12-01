"""
orchestratorv5.py

Automated version of v4. Replaces manual Ornith interaction (clipboard + Enter)
with direct subprocess calls to opencode. 

Checkpoints and escalations still pause for manual Kimi interaction.
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

# ── Configuration ──────────────────────────────────────────────────────────
OPENCODE_BIN = shutil.which("opencode")
if not OPENCODE_BIN:
    raise SystemExit("opencode not found in PATH. Install it and ensure it's available.")

ORNITH_TIMEOUT = 300  # seconds per write/edit step (LLM inference + disk I/O)


# ── Helpers ────────────────────────────────────────────────────────────────

def execute_command(command: str, project_dir: Path, timeout_seconds: int = 120) -> dict:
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
    print("\n" + "-" * 70)
    status = "TIMED OUT" if result["timed_out"] else f"exit code {result['exit_code']}"
    print(f"COMMAND EXECUTED ({status}): {result['command']}")
    if result["stdout"]:
        print("\n[STDOUT]")
        print(result["stdout"])
    if result["stderr"]:
        print("\n[STDERR]")
        print(result["stderr"])
    print("-" * 70)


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
        print("\n!! No valid JSON object boundaries found in the plan file at all.")
        print("   The file may be empty, or contain only preamble/explanation text.")
        raise SystemExit(1)
    text = text[first_brace:last_brace + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        print("\n!! JSON parse failed. Pinpointing the exact break location for you:\n")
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
        print("that wasn't escaped (literal newline instead of \n, or a literal \" instead")
        print("of \"). Fix the snippet shown above in your plan file and re-run.")
        raise SystemExit(1)


def load_state(state_path: Path) -> dict:
    if state_path.exists():
        return json.loads(state_path.read_text())
    return {"log": [], "next_index": 0, "pending_correction": None, "checkpoint_log": []}


def save_state(state_path: Path, state: dict) -> None:
    state_path.write_text(json.dumps(state, indent=2))


def build_opencode_prompt(step: dict, global_context: dict) -> str:
    action = step["action"]
    lines = []
    lines.append(f"[STEP {step['step_id']} — {action.upper()}]")
    lines.append("")
    lines.append("Global context for this project (only needed if Ornith's context was reset):")
    lines.append(json.dumps(global_context, indent=2))
    lines.append("")

    if action == "write_file":
        lines.append(f"Create file: {step['path']}")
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
    print("\n" + "=" * 70)
    print("ORCHESTRATOR — BUILDING OPENCODE PROMPT")
    print("=" * 70)
    print(build_opencode_prompt(step, global_context))
    print("=" * 70)


# ── opencode automation ───────────────────────────────────────────────────

def run_opencode_step(step: dict, global_context: dict, project_dir: Path) -> dict:
    """Execute a write_file or edit_file step via opencode subprocess."""
    prompt = build_opencode_prompt(step, global_context)

    cmd = [
        OPENCODE_BIN,
        "run",
        "--auto",           # auto-approve permissions (required for non-interactive)
        "--format", "json", # structured output for parsing
        prompt
    ]

    print(f"\n  -> invoking opencode: {' '.join(cmd[:5])} ... <prompt truncated>")

    try:
        result = subprocess.run(
            cmd,
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=ORNITH_TIMEOUT,
        )
        return {
            "command": " ".join(cmd),
            "exit_code": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "command": " ".join(cmd),
            "exit_code": None,
            "stdout": e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""),
            "stderr": e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""),
            "timed_out": True,
        }


def _output_suggests_escalation(stdout: str) -> bool:
    """Heuristic: does the model output indicate it hit its attempt limit?"""
    if not stdout:
        return False
    keywords = [
        "escalate", "exhausted", "refuse", "cannot complete",
        "hit limit", "unable to comply", "giving up", "i cannot",
    ]
    for line in stdout.strip().splitlines():
        try:
            event = json.loads(line)
            text = event.get("content", "") or event.get("text", "") or event.get("message", "")
            if text and any(kw in text.lower() for kw in keywords):
                return True
        except json.JSONDecodeError:
            if any(kw in line.lower() for kw in keywords):
                return True
    return False


def auto_detect_status(result: dict, step: dict, project_dir: Path) -> str:
    """Determine ornith_status from opencode result + filesystem verification."""
    if result["timed_out"]:
        print("  -> opencode timed out")
        return "blocked"

    if result["exit_code"] != 0:
        print(f"  -> opencode exited with code {result['exit_code']}")
        if _output_suggests_escalation(result.get("stdout", "")):
            return "escalate"
        return "blocked"

    # Exit code 0 — verify the expected outcome actually happened on disk
    if step["action"] == "write_file":
        target = project_dir / step["path"]
        if target.exists():
            print(f"  -> verified: {step['path']} exists on disk")
            return "done"
        else:
            print(f"  -> expected file {step['path']} NOT found on disk")
            if _output_suggests_escalation(result.get("stdout", "")):
                return "escalate"
            return "blocked"

    elif step["action"] == "edit_file":
        target = project_dir / step["path"]
        if target.exists():
            print(f"  -> verified: {step['path']} exists on disk")
            return "done"
        else:
            print(f"  -> expected file {step['path']} NOT found on disk")
            return "blocked"

    return "done"


# ── Checkpoint / escalation / recovery (unchanged logic) ───────────────────

def print_checkpoint_payload(checkpoint: dict, state: dict, plan: dict, project_dir: Path) -> None:
    print("\n" + "#" * 70)
    print(f"CHECKPOINT — after step {checkpoint['after_step_id']}")
    print("#" * 70)
    print("\n[REVIEW FOCUS]")
    print(checkpoint["review_focus"])
    print("\n[AUDIT INSTRUCTIONS]")
    print(checkpoint["audit_instructions"])

    live_files = {}
    for p in checkpoint.get("verify_paths", []):
        full = project_dir / p
        if full.exists():
            live_files[p] = full.read_text()
        else:
            live_files[p] = "[FILE NOT FOUND ON DISK]"

    payload = {
        "original_plan": plan,
        "steps_so_far": state["log"],
        "live_file_contents": live_files,
    }

    print("\n[PASTE THIS FULL PAYLOAD TO KIMI, ALONG WITH THE CHECKPOINT RE-INVOCATION CONTRACT]")
    print(json.dumps(payload, indent=2))
    print("#" * 70)


def collect_kimi_verdict() -> dict:
    print("\nPaste Kimi's checkpoint JSON verdict below. End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)
    return json.loads("\n".join(lines))


def find_checkpoint_after(plan: dict, step_id) -> dict | None:
    for cp in plan.get("checkpoints", []):
        if cp["after_step_id"] == step_id:
            return cp
    return None


def launch_recovery_option(step: dict, result: dict, project_dir: Path, state: dict, global_context: dict, plan: dict) -> None:
    ignores = [".git", "venv", "env", "__pycache__", ".pytest_cache", "node_modules", "test1", "test2"]
    fcode = []
    for path in project_dir.rglob("*.py"):
        if any(ignored in path.parts for ignored in ignores):
            continue
        try:
            content = path.read_text(encoding="utf-8")
            fcode.append(f"--- {path.relative_to(project_dir)} ---\n{content}\n")
        except Exception:
            pass
    fcode_str = "\n".join(fcode)

    print("\n" + "#" * 70)
    print("RECOVERY OPTION TRIGGERED")
    print("#" * 70)
    print("\n[PASTE THE FOLLOWING PROMPT TO THE LARGER LLM]")
    print("-" * 70)

    prompt = f"""
We encountered an issue while executing a Python script for the current step.

[STRICT GUIDELINES]
- Provide ONLY the necessary corrections to fix the problem that just occurred.
- DO NOT generate code or outputs to build anything beyond what was already coded by the smaller model. Your only job is to recover the current state.
- Output your response strictly as a JSON object representing a "correction_step" (same format as a single plan step: action, path, command, spec).

[ERROR DETAILS]
Command: {result['command']}
Timed Out: {result['timed_out']}
Exit Code: {result['exit_code']}
Stdout:
{result['stdout']}
Stderr:
{result['stderr']}

[PROJECT FCODE]
{fcode_str}

[GLOBAL CONTEXT]
{json.dumps(global_context, indent=2)}
"""
    print(prompt)
    print("-" * 70)

    print("\nPaste the LLM's recovery JSON step below. End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)

    try:
        text = "\n".join(lines).strip()
        if text.startswith("```"):
            block_lines = text.splitlines()
            if block_lines and block_lines[0].startswith("```"):
                block_lines = block_lines[1:]
            if block_lines and block_lines[-1].strip().startswith("```"):
                block_lines = block_lines[:-1]
            text = "\n".join(block_lines)

        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace != -1:
            text = text[first_brace:last_brace + 1]

        correction = json.loads(text)
        print("\n>>> Executing recovery correction step...")
        run_one_step(correction, global_context, project_dir, state, plan)
    except Exception as e:
        print(f"\n!! Failed to parse or execute recovery step: {e}")


def print_escalation_payload(step: dict, escalation_text: str, state: dict, plan: dict) -> None:
    print("\n" + "!" * 70)
    print(f"ESCALATION — step {step['step_id']} exhausted Ornith's 2-attempt limit")
    print("!" * 70)
    payload = {
        "type": "escalation",
        "original_plan": plan,
        "failed_step": step,
        "steps_so_far": state["log"],
        "ornith_escalation_report": escalation_text,
    }
    print("\n[PASTE THIS FULL PAYLOAD TO KIMI — it will replan or replace this step]")
    print(json.dumps(payload, indent=2))
    print("!" * 70)


def collect_kimi_escalation_verdict() -> dict:
    print("\nPaste Kimi's escalation JSON verdict below. End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)
    return json.loads("\n".join(lines))


def run_verify_command(verify_cmd: dict, project_dir: Path, state: dict) -> bool:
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
        print(f"\n>>> Verify command FAILED — will re-send context to Kimi for another round.")
    return passed


def _apply_escalation_verdict(verdict: dict, state: dict, plan: dict,
                               project_dir: Path, state_path: Path,
                               global_context: dict) -> None:
    status = verdict.get("escalation_status")
    if status == "replan":
        replacement = verdict["replacement_step"]
        print(f"\n>>> Kimi replanned step — executing replacement step {replacement['step_id']}")
        run_one_step(replacement, global_context, project_dir, state, plan)
        save_state(state_path, state)
        if "verify_command" in verdict:
            run_verify_command(verdict["verify_command"], project_dir, state)
            save_state(state_path, state)
    elif status == "replan_full":
        print("\n>>> Kimi issued a FULL REPLAN from the failing step onward.")
        print("    Injecting new steps into the plan and continuing...")
        new_steps = verdict.get("steps", [])
        plan["steps"] = plan["steps"][:state["next_index"]] + new_steps
        save_state(state_path, state)
    else:
        print(f"\n!! Unknown escalation_status '{status}' — check Kimi's response manually.")


# ── Core step execution ────────────────────────────────────────────────────

def run_one_step(step: dict, global_context: dict, project_dir: Path, state: dict, plan: dict) -> None:
    if step["action"] == "run_command":
        print_step(step, global_context)
        print("\n  -> executing this command directly (no Ornith needed for run_command)...")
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
                print("  >>> Next step is a verification checkpoint. Will pass failure data to Kimi.")
            else:
                print("  >>> No verification step follows. Launching recovery option...")
                launch_recovery_option(step, result, project_dir, state, global_context, plan)

        return

    # ── write_file / edit_file: automated via opencode ──
    print_step(step, global_context)
    print("\n  -> sending to Ornith via opencode (automated)...")

    result = run_opencode_step(step, global_context, project_dir)
    print_command_result(result)

    status = auto_detect_status(result, step, project_dir)
    print(f"\n  >>> Auto-detected status: {status}")

    state["log"].append({
        "step_id": step.get("step_id", "recovery"),
        "action": step["action"],
        "path": step.get("path"),
        "command": step.get("command"),
        "spec": step.get("spec"),
        "opencode_result": result,
        "ornith_status": status,
    })


def handle_checkpoint(checkpoint: dict, step: dict, state: dict, plan: dict,
                      project_dir: Path, state_path: Path, global_context: dict) -> None:
    while True:
        print_checkpoint_payload(checkpoint, state, plan, project_dir)
        verdict = collect_kimi_verdict()
        state["checkpoint_log"].append({"after_step_id": step["step_id"], "verdict": verdict})
        save_state(state_path, state)

        if verdict.get("checkpoint_status") == "pass":
            print(f"\n>>> Checkpoint PASSED: {verdict.get('notes', '')}")
            return

        print(f"\n>>> Checkpoint FAILED: {verdict.get('diagnosis')}")
        correction = verdict["correction_step"]
        run_one_step(correction, global_context, project_dir, state, plan)
        save_state(state_path, state)

        status = state["log"][-1].get("ornith_status", "unknown")
        if status == "escalate":
            escalation_text = state["log"][-1].get("opencode_result", {}).get("stdout", "[No opencode output captured]")
            print_escalation_payload(correction, escalation_text, state, plan)
            esc_verdict = collect_kimi_escalation_verdict()
            _apply_escalation_verdict(esc_verdict, state, plan, project_dir,
                                      state_path, global_context)
            save_state(state_path, state)

        if "verify_command" in verdict:
            run_verify_command(verdict["verify_command"], project_dir, state)
            save_state(state_path, state)


# ── Main loop ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan_file")
    parser.add_argument("--project-dir", default=".")
    args = parser.parse_args()

    plan_path = Path(args.plan_file)
    project_dir = Path(args.project_dir)
    state_path = plan_path.with_suffix(".state.json")

    plan = load_json(plan_path)
    state = load_state(state_path)
    steps = plan["steps"]
    global_context = plan["global_context"]

    if state.get("pending_correction"):
        correction = state["pending_correction"]
        print("\n>>> Resuming with pending CORRECTION step from last checkpoint failure.")
        run_one_step(correction, global_context, project_dir, state, plan)
        state["pending_correction"] = None
        save_state(state_path, state)

    while state["next_index"] < len(steps):
        step = steps[state["next_index"]]
        run_one_step(step, global_context, project_dir, state, plan)
        state["next_index"] += 1
        save_state(state_path, state)

        if step["action"] in ("write_file", "edit_file"):
            status = state["log"][-1].get("ornith_status", "unknown")

            if status == "escalate":
                escalation_text = state["log"][-1].get("opencode_result", {}).get("stdout", "[No opencode output captured]")
                print_escalation_payload(step, escalation_text, state, plan)
                verdict = collect_kimi_escalation_verdict()
                _apply_escalation_verdict(verdict, state, plan, project_dir,
                                          state_path, global_context)
                save_state(state_path, state)
                continue
            # "done" or "blocked" → continue automatically

        checkpoint = find_checkpoint_after(plan, step["step_id"])
        if checkpoint:
            handle_checkpoint(checkpoint, step, state, plan,
                              project_dir, state_path, global_context)

    print("\nAll steps complete. Final state saved to:", state_path)


if __name__ == "__main__":
    main()
