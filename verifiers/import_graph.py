import ast
import json
import sys
import pathlib

def main():
    try:
        root_idx = sys.argv.index("--root")
        root = pathlib.Path(sys.argv[root_idx + 1])
    except (ValueError, IndexError):
        print("Usage: python import_graph.py --root <dir> --expect <json_file>")
        sys.exit(1)

    try:
        expect_idx = sys.argv.index("--expect")
        expected_file = pathlib.Path(sys.argv[expect_idx + 1])
        expected = json.loads(expected_file.read_text())
    except (ValueError, IndexError, FileNotFoundError, json.JSONDecodeError):
        print("Error: Invalid or missing --expect JSON file")
        sys.exit(1)

    actual_exports = {}
    for py in root.rglob("*.py"):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    # STRICTNESS FIX: Only track public symbols to avoid noise
                    if not node.name.startswith('_'):
                        actual_exports.setdefault(py.stem, []).append(node.name)
        except SyntaxError as e:
            # STRICTNESS FIX: Do not swallow syntax errors. Fail immediately.
            print(f"IMPORT_GRAPH_MISMATCH: SyntaxError in {py}: {e}")
            sys.exit(1)
        except Exception as e:
            print(f"IMPORT_GRAPH_MISMATCH: Failed to read {py}: {e}")
            sys.exit(1)

    mismatch = {}
    for k, v in expected.items():
        diff = list(set(actual_exports.get(k, [])) ^ set(v))
        if diff:
            mismatch[k] = diff
            
    # Strict mode: Flag unexpected files that export public symbols
    unexpected_files = set(actual_exports.keys()) - set(expected.keys())
    if unexpected_files:
        mismatch["__unexpected_files__"] = list(unexpected_files)

    if mismatch:
        print("IMPORT_GRAPH_MISMATCH")
        print(json.dumps(mismatch, indent=2))
        sys.exit(1)
        
    print("IMPORT_GRAPH_OK")

if __name__ == "__main__":
    main()