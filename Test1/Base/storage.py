import json
from datetime import datetime, timezone
from pathlib import Path


TASKS_FILE = "tasks.json"


class Task:
    def __init__(self, title: str, tags=None):
        self.id = None
        self.title = title
        self.tags = tags if tags else []
        self.completed = False
        self.created_at = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "tags": self.tags,
            "completed": self.completed,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Task":
        task = cls(title=data["title"], tags=data.get("tags", []))
        task.id = data["id"]
        task.completed = data["completed"]
        task.created_at = data["created_at"]
        return task


def load_tasks() -> list[Task]:
    path = Path(TASKS_FILE)
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    tasks = [Task.from_dict(item) for item in data]
    return tasks


def save_tasks(tasks: list[Task]) -> None:
    path = Path(TASKS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump([t.to_dict() for t in tasks], f, indent=2)


def add_task(title: str, tags=None) -> Task:
    tasks = load_tasks()
    if not tasks:
        new_id = 1
    else:
        new_id = max(t.id for t in tasks) + 1
    task = Task(title=title, tags=tags)
    task.id = new_id
    tasks.append(task)
    save_tasks(tasks)
    return task


def list_tasks(tag=None, pending_only=False):
    tasks = load_tasks()
    if tag:
        tasks = [t for t in tasks if tag.lower() in " ".join(t.tags).lower()]
    if pending_only:
        tasks = [t for t in tasks if not t.completed]
    return tasks


def complete_task(task_id: int) -> Task | None:
    tasks = load_tasks()
    for i, task in enumerate(tasks):
        if task.id == task_id:
            tasks[i].completed = True
            save_tasks(tasks)
            return tasks[i]
    return None


def delete_task(task_id: int) -> bool:
    tasks = load_tasks()
    before = len(tasks)
    tasks = [t for t in tasks if t.id != task_id]
    if len(tasks) == before:
        return False
    save_tasks(tasks)
    return True
