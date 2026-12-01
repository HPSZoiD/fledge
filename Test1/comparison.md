# Task Tracker: Base vs Hybrid Architecture Comparison

## Overview

| Aspect | Base (`Base/`) | Hybrid (`task-tracker/`) |
|--------|----------------|--------------------------|
| **Total lines** | 161 (main: 71, storage: 90) | 132 (main: 80, storage: 52) |
| **Files** | `main.py`, `storage.py` | `main.py`, `storage.py` |
| **Task model** | Custom `Task` class with manual `to_dict`/`from_dict` | `@dataclass` with `asdict` |
| **Architecture** | Storage layer owns business logic (CRUD) | Storage layer is thin (I/O helpers); logic in `main.py` |
| **CLI dispatch** | `if/elif` chain on `args.command` | `argparse` subparser `set_defaults(func=...)` |
| **Python version** | Type hints compatible with 3.10+ (`list[Task]`, `X \| None`) | Uses `typing.List` (3.8+) |
| **Timezone** | Uses `datetime.now(timezone.utc)` | Uses `datetime.now()` (naive) |

---

## storage.py — Side by Side

### Imports & Task Model

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| import json | import json |
| from datetime import datetime, timezone | from dataclasses import dataclass, asdict |
| from pathlib import Path | from datetime import datetime |
| | from pathlib import Path |
| | from typing import List |
| | |
| TASKS_FILE = "tasks.json" | @dataclass |
| | class Task: |
| class Task: |     id: int |
|     def __init__(self, title: str, tags=None): |     title: str |
|         self.id = None |     tags: List[str] |
|         self.title = title |     completed: bool = False |
|         self.tags = tags if tags else [] |     created_at: str = '' |
|         self.completed = False | |
|         self.created_at = datetime.now(timezone.utc).isoformat() | TASKS_FILE = Path('tasks.json') |
| | |
|     def to_dict(self) -> dict: | |
|         return { | |
|             "id": self.id, | |
|             "title": self.title, | |
|             "tags": self.tags, | |
|             "completed": self.completed, | |
|             "created_at": self.created_at, | |
|         } | |
| | |
|     @classmethod | |
|     def from_dict(cls, data: dict) -> "Task": | |
|         task = cls(title=data["title"], tags=data.get("tags", [])) | |
|         task.id = data["id"] | |
|         task.completed = data["completed"] | |
|         task.created_at = data["created_at"] | |
|         return task | |

### Load/Save Functions

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def load_tasks() -> list[Task]: | def load_tasks() -> List[Task]: |
|     path = Path(TASKS_FILE) |     if not TASKS_FILE.exists(): |
|     if not path.exists(): |         return [] |
|         return [] |     try: |
|     with open(path, "r", encoding="utf-8") as f: |         with open(TASKS_FILE, 'r', encoding='utf-8') as f: |
|         data = json.load(f) |             data = json.load(f) |
|     tasks = [Task.from_dict(item) for item in data] |         if not isinstance(data, list): |
|     return tasks |             return [] |
| |         return [Task(**item) for item in data] |
| def save_tasks(tasks: list[Task]) -> None: |     except Exception: |
|     path = Path(TASKS_FILE) |         return [] |
|     with open(path, "w", encoding="utf-8") as f: | |
|         json.dump([t.to_dict() for t in tasks], f, indent=2) | def save_tasks(tasks: List[Task]) -> None: |
| |     with open(TASKS_FILE, 'w', encoding='utf-8') as f: |
| |         json.dump([asdict(task) for task in tasks], f, indent=2) |
| | |
| | def next_id(tasks: List[Task]) -> int: |
| |     if not tasks: |
| |         return 1 |
| |     return max(t.id for t in tasks) + 1 |

### Business Logic

| Base (CRUD in storage) | Hybrid (helpers only in storage; logic in main) |
|------|----------------------|
| ```python | ```python |
| def add_task(title: str, tags=None) -> Task: | def create_task(title: str, tags: List[str], tasks: List[Task]) -> Task: |
|     tasks = load_tasks() |     task = Task( |
|     if not tasks: |         id=next_id(tasks), |
|         new_id = 1 |         title=title, |
|     else: |         tags=tags, |
|         new_id = max(t.id for t in tasks) + 1 |         completed=False, |
|     task = Task(title=title, tags=tags) |         created_at=datetime.now().isoformat() |
|     task.id = new_id |     ) |
|     tasks.append(task) |     return task |
|     save_tasks(tasks) | |
|     return task | |
| | |
| def list_tasks(tag=None, pending_only=False): | *(No list/complete/delete helpers — done in main.py)* |
|     tasks = load_tasks() | |
|     if tag: | |
|         tasks = [t for t in tasks if tag.lower() in " ".join(t.tags).lower()] | |
|     if pending_only: | |
|         tasks = [t for t in tasks if not t.completed] | |
|     return tasks | |
| | |
| def complete_task(task_id: int) -> Task \| None: | |
|     tasks = load_tasks() | |
|     for i, task in enumerate(tasks): | |
|         if task.id == task_id: | |
|             tasks[i].completed = True | |
|             save_tasks(tasks) | |
|             return tasks[i] | |
|     return None | |
| | |
| def delete_task(task_id: int) -> bool: | |
|     tasks = load_tasks() | |
|     before = len(tasks) | |
|     tasks = [t for t in tasks if t.id != task_id] | |
|     if len(tasks) == before: | |
|         return False | |
|     save_tasks(tasks) | |
|     return True | |

---

## main.py — Side by Side

### Imports

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| import argparse | import argparse |
| import sys | import sys |
| | from storage import Task, load_tasks, save_tasks, create_task |
| from storage import add_task, complete_task, delete_task, list_tasks | |

### `cmd_add`

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def cmd_add(args): | def cmd_add(args): |
|     tags = args.tags.split(",") if args.tags else None |     tasks = load_tasks() |
|     task = add_task(args.title, tags) |     tags = args.tags.split(',') if args.tags is not None else [] |
|     print(f"Added task {task.id}: \"{task.title}\"") |     task = create_task(title=args.title, tags=tags, tasks=tasks) |
| |     tasks.append(task) |
| |     save_tasks(tasks) |
| |     print(task.id) |

### `cmd_list`

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def cmd_list(args): | def cmd_list(args): |
|     tasks = list_tasks(tag=args.tag, pending_only=args.pending) |     tasks = load_tasks() |
|     if not tasks: |     if args.tag: |
|         print("No tasks found.") |         tasks = [t for t in tasks if args.tag in t.tags] |
|         return |     if args.pending: |
|     for t in tasks: |         tasks = [t for t in tasks if not t.completed] |
|         tag_str = ", ".join(t.tags) if t.tags else "" |     for task in tasks: |
|         status = "[x]" if t.completed else "[ ]" |         print(format_task(task)) |
|         print(f"{status} [{t.id}] {t.title} — tags: [{tag_str}]") | |

### `cmd_complete`

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def cmd_complete(args): | def cmd_complete(args): |
|     task = complete_task(args.id) |     tasks = load_tasks() |
|     if not task: |     task = next((t for t in tasks if t.id == args.id), None) |
|         print("Error: Task not found.", file=sys.stderr) |     if task is None: |
|         sys.exit(1) |         print(f"Error: Task with id {args.id} does not exist.", file=sys.stderr) |
|     print(f"Completed task {task.id}: \"{task.title}\"") |         sys.exit(1) |
| |     task.completed = True |
| |     save_tasks(tasks) |
| |     print(f"Task {args.id} marked as completed.") |

### `cmd_delete`

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def cmd_delete(args): | def cmd_delete(args): |
|     removed = delete_task(args.id) |     tasks = load_tasks() |
|     if not removed: |     task = next((t for t in tasks if t.id == args.id), None) |
|         print("Error: Task not found.", file=sys.stderr) |     if task is None: |
|         sys.exit(1) |         print(f"Error: Task with id {args.id} does not exist.", file=sys.stderr) |
|     print(f"Deleted task {args.id}.") |         sys.exit(1) |
| |     tasks.remove(task) |
| |     save_tasks(tasks) |
| |     print(f"Task {args.id} deleted.") |

### main() — Argument Parsing & Dispatch

| Base | Hybrid (task-tracker) |
|------|----------------------|
| ```python | ```python |
| def main(): | def main(): |
|     parser = argparse.ArgumentParser(description="Task tracker CLI") |     parser = argparse.ArgumentParser(description='Task Tracker CLI') |
|     subparsers = parser.add_subparsers(dest="command", required=True) |     subparsers = parser.add_subparsers(dest='command', required=True) |
| | |
|     add_parser = subparsers.add_parser("add", help="Add a new task") |     add_parser = subparsers.add_parser('add', help='Add a new task') |
|     add_parser.add_argument("title", help="Task title") |     add_parser.add_argument('title', type=str, help='Task title') |
|     add_parser.add_argument("--tags", default=None, help="Comma-separated tags (optional)") |     add_parser.add_argument('--tags', type=str, default=None, help='Comma-separated tags') |
| |     add_parser.set_defaults(func=cmd_add) |
|     list_parser = subparsers.add_parser("list", help="List tasks") |     list_parser = subparsers.add_parser('list', help='List tasks') |
|     list_parser.add_argument("--tag", dest="tag", default=None, help="Filter by tag") |     list_parser.add_argument('--tag', type=str, default=None, help='Filter by tag') |
|     list_parser.add_argument("--pending", action="store_true", help="Show only incomplete tasks") |     list_parser.add_argument('--pending', action='store_true', help='Show only pending tasks') |
| |     list_parser.set_defaults(func=cmd_list) |
|     complete_parser = subparsers.add_parser("complete", help="Mark a task as completed") |     complete_parser = subparsers.add_parser('complete', help='Mark task as completed') |
|     complete_parser.add_argument("--id", type=int, required=True, help="Task id to complete") |     complete_parser.add_argument('--id', type=int, required=True, help='Task ID to complete') |
| |     complete_parser.set_defaults(func=cmd_complete) |
|     delete_parser = subparsers.add_parser("delete", help="Delete a task") |     delete_parser = subparsers.add_parser('delete', help='Delete a task') |
|     delete_parser.add_argument("--id", type=int, required=True, help="Task id to delete") |     delete_parser.add_argument('--id', type=int, required=True, help='Task ID to delete') |
| |     delete_parser.set_defaults(func=cmd_delete) |
|     args = parser.parse_args() |     args = parser.parse_args() |
| |     args.func(args) |
|     if args.command == "add": | |
|         cmd_add(args) | |
|     elif args.command == "list": | |
|         cmd_list(args) | |
|     elif args.command == "complete": | |
|         cmd_complete(args) | |
|     elif args.command == "delete": | |
|         cmd_delete(args) | |

---

## Key Architectural Differences

| Concern | Base (monolithic storage) | Hybrid (thin storage + CLI logic) |
|---------|--------------------------|-----------------------------------|
| **Task definition** | Manual class with `__init__`, `to_dict`, `from_dict` ≈ 20 lines | `@dataclass` with `asdict` — 5 lines |
| **ID generation** | Inline in `add_task()` | Extracted to `next_id()` helper |
| **Filter/list logic** | In `storage.list_tasks()` function | Inline in `cmd_list()` in `main.py` |
| **Complete/Delete** | Dedicated functions in storage | Inline in main using `load_tasks`/`save_tasks` |
| **Error handling** | Returns `None`/`False`, main checks | `next()` with `None` check, main handles |
| **CLI dispatch** | `if/elif` chain on string | `set_defaults(func=...)` — calls `args.func(args)` |
| **Resilience** | No try/except on JSON load | `try/except` on JSON load, checks `isinstance(data, list)` |
| **Data file path** | Plain string `"tasks.json"` | `Path('tasks.json')` object |
