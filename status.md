Orchestrator.py:
import xml.etree.ElementTree as ET
from pathlib import Path

def _parse_junit_root(captured: dict, project_dir: Path) -> ET.Element | None:
    """Finds and parses the JUnit XML file from captured evidence."""
    # Look for the artifact path in the witness's evidence_capture list
    # Usually named something like 'reports/auth_unit.xml'
    xml_path = None
    for key, val in captured.items():
        if key.endswith(".xml") and isinstance(val, str):
            xml_path = project_dir / key
            break
            
    if not xml_path or not xml_path.exists():
        return None
        
    try:
        tree = ET.parse(xml_path)
        return tree.getroot()
    except ET.ParseError:
        return None

def parse_junit_failures(captured: dict, project_dir: Path) -> int | None:
    """Extracts the total number of failures from the JUnit XML root."""
    root = _parse_junit_root(captured, project_dir)
    if root is None:
        return None
    
    # Handle cases where pytest might wrap things in a <testsuites> root
    if root.tag == "testsuites":
        root = root.find("testsuite")
        if root is None:
            return None
            
    # Strip namespace if present (e.g., pytest sometimes adds them)
    failures_str = root.get("failures", "0")
    try:
        return int(failures_str)
    except ValueError:
        return None

def parse_junit_errors(captured: dict, project_dir: Path) -> int | None:
    """Extracts the total number of errors from the JUnit XML root."""
    root = _parse_junit_root(captured, project_dir)
    if root is None:
        return None
        
    if root.tag == "testsuites":
        root = root.find("testsuite")
        if root is None:
            return None
            
    errors_str = root.get("errors", "0")
    try:
        return int(errors_str)
    except ValueError:
        return None


## verifiers/import_graph.py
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
                    actual_exports.setdefault(py.stem, []).append(node.name)
        except Exception:
            pass # ignore unparseable or non-utf8 files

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