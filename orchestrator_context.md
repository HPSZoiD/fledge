# Orchestrator Context

## orchestrator_v3.py — Full Code

```python
"""
orchestrator_v3.py

Pure non-AI sequencer. No model calls of any kind. Ornith runs inside opencode, where it
already has file read/write/command tools. This script's only job is to walk Kimi's
typed-action plan in order and print, for each step, the exact prompt you should paste
into opencode for Ornith to execute.

Flow:
  1. For every step, print the full instruction (action type, path/command, spec, global
     context as needed) — this is what you paste into opencode.
  2. You paste it, Ornith (inside opencode) executes it for real against the filesystem.
  3. Press ENTER here once it's done, the script moves to the next step.
  4. At checkpoints: reads the real files listed in verify_paths directly off disk
     (project_dir), bundles them with the step history, and prints the exact payload to
     paste into Kimi for the audit. You paste Kimi's verdict back in.   sZ  ++ 
  5. If checkpoint fails, the correction_step is printed next as a step to paste into
     opencode, same as any normal step.

State persists to <plan>.state.json so you can stop/resume mid-pipeline.

Usage:
    python orchestrator_v3.py plan.json [--project-dir ./my_project]
"""

import argparse
import json
import subprocess
from pathlib import Path


def execute_command(command: str, project_dir: Path, timeout_seconds: int = 120) -> dict:
    """Actually runs a run_command step via subprocess in project_dir and captures
    real stdout/stderr/exit code, instead of just printing it for manual execution.
    This is safe to automate because run_command steps don't need Ornith's generation —
    they're just shell commands the planner already specified exactly."""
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

    # Strip common wrapper artifacts: markdown code fences and any preamble/postamble
    # text before the first { or after the last }.
    text = raw.strip()
    if text.startswith("```"):
        # remove opening fence line (``` or ```json) and trailing fence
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
        print("that wasn't escaped (literal newline instead of \\n, or a literal \" instead")
        print("of \\\"). Fix the snippet shown above in your plan file and re-run.")
        raise SystemExit(1)


def load_state(state_path: Path) -> dict:
    if state_path.exists():
        return json.loads(state_path.read_text())
    return {"log": [], "next_index": 0, "pending_correction": None, "checkpoint_log": []}


def save_state(state_path: Path, state: dict) -> None:
    state_path.write_text(json.dumps(state, indent=2))


def build_opencode_prompt(step: dict, global_context: dict) -> str:
    """Builds the exact text block to paste into opencode for Ornith to execute."""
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
    print("PASTE THE BLOCK BELOW INTO OPENCODE")
    print("=" * 70)
    print(build_opencode_prompt(step, global_context))
    print("=" * 70)


def confirm_applied() -> None:
    input("\nPress ENTER once Ornith/opencode has executed this and it's done... ")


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


def run_one_step(step: dict, global_context: dict, project_dir: Path, state: dict) -> None:
    if step["action"] == "run_command":
        print_step(step, global_context)
        print("\n  -> executing this command directly (no Ornith needed for run_command)...")
        result = execute_command(step["command"], project_dir)
        print_command_result(result)
        if result["timed_out"]:
            print("\n  !! Command timed out. You may want to investigate manually.")
        elif result["exit_code"] != 0:
            print(f"\n  !! Command exited non-zero ({result['exit_code']}). Review output above.")
        state["log"].append({
            "step_id": step["step_id"],
            "action": step["action"],
            "path": step.get("path"),
            "command": step.get("command"),
            "spec": step.get("spec"),
            "command_result": result,
        })
        return

    # write_file / edit_file still go through opencode manually, since Ornith needs to
    # actually generate the content with real file tools.
    print_step(step, global_context)
    confirm_applied()
    state["log"].append({
        "step_id": step["step_id"],
        "action": step["action"],
        "path": step.get("path"),
        "command": step.get("command"),
        "spec": step.get("spec"),
    })


def ornith_escalated(state: dict) -> bool:
    """Check if the last write_file/edit_file step logged by Ornith was an escalation."""
    for entry in reversed(state["log"]):
        if entry.get("action") in ("write_file", "edit_file"):
            return entry.get("ornith_status") == "escalate"
    return False


def collect_ornith_status() -> str:
    """After you've pasted a step into opencode and Ornith responded, ask what the outcome was."""
    print("\nWhat was Ornith's outcome for this step?")
    print("  [1] done — step completed successfully")
    print("  [2] escalate — Ornith hit its 2-attempt limit and refused to continue")
    print("  [3] blocked — Ornith reported a conflict/missing dependency on first attempt")
    while True:
        choice = input("Enter 1, 2, or 3: ").strip()
        if choice == "1":
            return "done"
        elif choice == "2":
            return "escalate"
        elif choice == "3":
            return "blocked"
        print("  Invalid choice — enter 1, 2, or 3.")


def collect_escalation_details() -> str:
    """Collect Ornith's escalation report to bundle into the Kimi payload."""
    print("\nPaste Ornith's full escalation report below (the STATUS: escalate block).")
    print("End input with a single line: END")
    lines = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)
    return "\n".join(lines)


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
    """Run Kimi's paired verify_command after a correction. Returns True if it passed."""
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


def handle_checkpoint(checkpoint: dict, step: dict, state: dict, plan: dict,
                      project_dir: Path, state_path: Path, global_context: dict) -> None:
    """Full checkpoint loop: audit → correct → verify → repeat until pass."""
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
        run_one_step(correction, global_context, project_dir, state)
        save_state(state_path, state)

        # Check if Ornith escalated on the correction itself
        status = collect_ornith_status()
        if status == "escalate":
            escalation_text = collect_escalation_details()
            state["log"][-1]["ornith_status"] = "escalate"
            save_state(state_path, state)
            print_escalation_payload(correction, escalation_text, state, plan)
            esc_verdict = collect_kimi_escalation_verdict()
            _apply_escalation_verdict(esc_verdict, state, plan, project_dir,
                                      state_path, global_context)
            save_state(state_path, state)
        else:
            state["log"][-1]["ornith_status"] = status
            save_state(state_path, state)

        # Run the paired verify_command — if it passes, loop back to re-audit.
        # If it fails, loop back anyway — Kimi will see the new verify output in the log.
        if "verify_command" in verdict:
            run_verify_command(verdict["verify_command"], project_dir, state)
            save_state(state_path, state)
        # Loop: re-audit checkpoint with updated live files and log.


def _apply_escalation_verdict(verdict: dict, state: dict, plan: dict,
                               project_dir: Path, state_path: Path,
                               global_context: dict) -> None:
    """Apply whatever Kimi decided at an escalation point."""
    status = verdict.get("escalation_status")
    if status == "replan":
        replacement = verdict["replacement_step"]
        print(f"\n>>> Kimi replanned step — executing replacement step {replacement['step_id']}")
        run_one_step(replacement, global_context, project_dir, state)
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
        run_one_step(correction, global_context, project_dir, state)
        state["pending_correction"] = None
        save_state(state_path, state)

    while state["next_index"] < len(steps):
        step = steps[state["next_index"]]
        run_one_step(step, global_context, project_dir, state)
        state["next_index"] += 1
        save_state(state_path, state)

        # For write_file/edit_file steps, ask what Ornith's outcome actually was.
        if step["action"] in ("write_file", "edit_file"):
            status = collect_ornith_status()
            state["log"][-1]["ornith_status"] = status
            save_state(state_path, state)

            if status == "escalate":
                escalation_text = collect_escalation_details()
                print_escalation_payload(step, escalation_text, state, plan)
                verdict = collect_kimi_escalation_verdict()
                _apply_escalation_verdict(verdict, state, plan, project_dir,
                                          state_path, global_context)
                save_state(state_path, state)
                continue  # re-evaluate next_index after potential replan

        checkpoint = find_checkpoint_after(plan, step["step_id"])
        if checkpoint:
            handle_checkpoint(checkpoint, step, state, plan,
                              project_dir, state_path, global_context)

    print("\nAll steps complete. Final state saved to:", state_path)


if __name__ == "__main__":
    main()
```

---

## plan.json — File Structure Skeleton

```json
{
    "project_name": "<string>",
    "objective": "<string>",
    "global_context": {
        "tech_stack": ["<string>", ...],
        "file_structure": "<string>",
        "conventions": "<string>"
    },
    "steps": [
        {
            "step_id": "<int>",
            "action": "<string: 'write_file' | 'edit_file' | 'run_command'>",
            "path": "<string (optional)>",
            "spec": "<string (optional)>",
            "expected_output": "<string (optional)>",
            "command": "<string (optional, only for run_command)>"
        }
    ],
    "checkpoints": [
        {
            "after_step_id": "<int>",
            "review_focus": "<string>",
            "verify_paths": ["<string>", ...],
            "audit_instructions": "<string>"
        }
    ]
}
```

### Field Descriptions

| Field | Type | Description |
|---|---|---|
| `project_name` | string | Name of the project being built |
| `objective` | string | One-line goal of the project |
| `global_context` | object | Context passed to opencode for every step |
| `global_context.tech_stack` | string[] | Languages, libraries, and versions |
| `global_context.file_structure` | string | Tree-like layout of files to create |
| `global_context.conventions` | string | Coding conventions (typing, frameworks, etc.) |
| `steps` | object[] | Ordered list of actions to execute |
| `steps[].step_id` | int | Unique step identifier |
| `steps[].action` | string | One of `write_file`, `edit_file`, `run_command` |
| `steps[].path` | string | Target file path (for write_file/edit_file) |
| `steps[].spec` | string | Full specification/code to generate |
| `steps[].expected_output` | string | Success criteria for this step |
| `steps[].command` | string | Shell command (for run_command only) |
| `checkpoints` | object[] | Optional verification points after specific steps |
| `checkpoints[].after_step_id` | int | Which step to verify after |
| `checkpoints[].review_focus` | string | What the auditor should check |
| `checkpoints[].verify_paths` | string[] | Files to read from disk and include in audit payload |
| `checkpoints[].audit_instructions` | string | Detailed instructions for the auditor LLM |

### State File (`plan.state.json`) Structure

```json
{
    "log": [ ... ],
    "next_index": <int>,
    "pending_correction": null | <object>,
    "checkpoint_log": [ ... ]
}
```

- `log` — Array of executed step records (each includes `step_id`, `action`, `path`, `command`, `spec`, optionally `command_result` or `opencode_result` and `ornith_status`)
- `next_index` — Index of the next step to execute (resume point)
- `pending_correction` — A correction step queued from a failed checkpoint (null if none)
- `checkpoint_log` — Array of checkpoint verdict records
