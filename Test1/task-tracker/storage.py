import json
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import List


@dataclass
class Task:
    id: int
    title: str
    tags: List[str]
    completed: bool = False
    created_at: str = ''


TASKS_FILE = Path('tasks.json')


def load_tasks() -> List[Task]:
    if not TASKS_FILE.exists():
        return []
    try:
        with open(TASKS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        return [Task(**item) for item in data]
    except Exception:
        return []


def save_tasks(tasks: List[Task]) -> None:
    with open(TASKS_FILE, 'w', encoding='utf-8') as f:
        json.dump([asdict(task) for task in tasks], f, indent=2)


def next_id(tasks: List[Task]) -> int:
    if not tasks:
        return 1
    return max(t.id for t in tasks) + 1


def create_task(title: str, tags: List[str], tasks: List[Task]) -> Task:
    task = Task(
        id=next_id(tasks),
        title=title,
        tags=tags,
        completed=False,
        created_at=datetime.now().isoformat()
    )
    return task
