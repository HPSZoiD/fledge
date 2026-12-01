import subprocess
import shutil
import json
import os
from pathlib import Path

OPENCODE = shutil.which("opencode")
PROJECT_DIR = Path("D:/Fledge")  # adjust if needed
TEST_FILE_1 = PROJECT_DIR / "test_dryrun_1.txt"
TEST_FILE_2 = PROJECT_DIR / "test_dryrun_2.txt"

def run_opencode(prompt, timeout=120):
    """Run opencode with the correct flags (no -m, yes --auto, yes --format json)."""
    cmd = [OPENCODE, "run", "--auto", "--format", "json", prompt]
    result = subprocess.run(
        cmd,
        cwd=str(PROJECT_DIR),
        capture_output=True,
        text=True,
        timeout=timeout
    )
    return result

def parse_status(stdout):
    """Try to extract whether the model completed successfully from JSON output."""
    try:
        # The output might be multiple JSON lines; grab the last one
        lines = [l for l in stdout.strip().splitlines() if l.strip()]
        if not lines:
            return "no_output"
        last = json.loads(lines[-1])
        if last.get("type") == "error":
            return f"error: {last.get('error', {}).get('data', {}).get('message', 'unknown')}"
        # Look for a done/completion marker in the JSON stream
        return "completed"
    except json.JSONDecodeError:
        return "raw_text"

print(f"opencode binary: {OPENCODE}")
print("=" * 60)

# --- CHECK 1: Basic completion ---
print("\n[CHECK 1] Basic completion — does it return without hanging?")
r1 = run_opencode("Say the word 'pong' and nothing else.")
print(f"  Return code: {r1.returncode}")
print(f"  Status: {parse_status(r1.stdout)}")
if r1.returncode == 0:
    print("  ✓ PASS — Process returned, no hang.")
else:
    print(f"  ✗ FAIL — Exit code {r1.returncode}, stderr: {r1.stderr[:200]}")

# --- CHECK 2: Real file write with --auto ---
print("\n[CHECK 2] Real file write — does --auto actually create the file?")
# Clean up first
TEST_FILE_1.unlink(missing_ok=True)

r2 = run_opencode(
    "Create a file called test_dryrun_1.txt in the current directory "
    "with the exact text 'dryrun_success' inside it. No extra commentary."
)
print(f"  Return code: {r2.returncode}")
print(f"  Status: {parse_status(r2.stdout)}")

if TEST_FILE_1.exists():
    content = TEST_FILE_1.read_text().strip()
    if "dryrun_success" in content:
        print(f"  ✓ PASS — File created with correct content: '{content}'")
    else:
        print(f"  ✗ FAIL — File exists but wrong content: '{content}'")
else:
    print("  ✗ FAIL — File was NOT created on disk. --auto may not be granting write permissions.")
    print(f"  (stdout snippet: {r2.stdout[:300]})")

# --- CHECK 3: Session isolation ---
print("\n[CHECK 3] Session isolation — does call 2 know about call 1?")
TEST_FILE_2.unlink(missing_ok=True)

r3a = run_opencode(
    "Remember this secret code: BLUE-FINCH-42. Just reply 'acknowledged'."
)
print(f"  Call 1 return code: {r3a.returncode}")

r3b = run_opencode(
    "What was the secret code I just told you? Reply only with the code or 'none'."
)
print(f"  Call 2 return code: {r3b.returncode}")

# Check if the second response contains the code
if "BLUE-FINCH-42" in r3b.stdout:
    print("  ✗ FAIL — Context leaked between calls. Second call remembered the first.")
    print("  (This means 'fresh session per step' is NOT working.)")
else:
    print("  ✓ PASS — No context bleed. Each call is isolated.")
    print(f"  (Call 2 response: {r3b.stdout[:200]})")

print("\n" + "=" * 60)
print("Dry run complete. If all three pass, the automation primitive is ready.")