import subprocess, shutil

bin_path = shutil.which("opencode")

# Test 1: Simple hello, no -m, with --format json
result = subprocess.run(
    [bin_path, "run", "--format", "json", "say hello"],
    capture_output=True, text=True, timeout=60
)
print(f"Return code: {result.returncode}")
print(f"STDOUT:\n{result.stdout[:1000]}")

# Test 2: File write with --auto (non-interactive permission approval), no -m
result = subprocess.run(
    [bin_path, "run", "--auto", "--format", "json",
     "Create a file called test_auto.txt with the word 'hello' inside it."],
    capture_output=True, text=True, timeout=120
)
print(f"\nReturn code: {result.returncode}")
print(f"STDOUT:\n{result.stdout[:2000]}")
print(f"STDERR:\n{result.stderr[:500]}")