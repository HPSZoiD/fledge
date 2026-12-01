import argparse
import sys
from storage import Task, load_tasks, save_tasks, create_task


def format_task(task: Task) -> str:
    tags_str = ', '.join(task.tags) if task.tags else 'none'
    completed_str = 'Yes' if task.completed else 'No'
    return f"[{task.id}] {task.title} | Tags: {tags_str} | Completed: {completed_str} | Created: {task.created_at}"


def cmd_add(args):
    tasks = load_tasks()
    tags = args.tags.split(',') if args.tags is not None else []
    task = create_task(title=args.title, tags=tags, tasks=tasks)
    tasks.append(task)
    save_tasks(tasks)
    print(task.id)


def cmd_list(args):
    tasks = load_tasks()
    if args.tag:
        tasks = [t for t in tasks if args.tag in t.tags]
    if args.pending:
        tasks = [t for t in tasks if not t.completed]
    for task in tasks:
        print(format_task(task))


def cmd_complete(args):
    tasks = load_tasks()
    task = next((t for t in tasks if t.id == args.id), None)
    if task is None:
        print(f"Error: Task with id {args.id} does not exist.", file=sys.stderr)
        sys.exit(1)
    task.completed = True
    save_tasks(tasks)
    print(f"Task {args.id} marked as completed.")


def cmd_delete(args):
    tasks = load_tasks()
    task = next((t for t in tasks if t.id == args.id), None)
    if task is None:
        print(f"Error: Task with id {args.id} does not exist.", file=sys.stderr)
        sys.exit(1)
    tasks.remove(task)
    save_tasks(tasks)
    print(f"Task {args.id} deleted.")


def main():
    parser = argparse.ArgumentParser(description='Task Tracker CLI')
    subparsers = parser.add_subparsers(dest='command', required=True)

    add_parser = subparsers.add_parser('add', help='Add a new task')
    add_parser.add_argument('title', type=str, help='Task title')
    add_parser.add_argument('--tags', type=str, default=None, help='Comma-separated tags')
    add_parser.set_defaults(func=cmd_add)

    list_parser = subparsers.add_parser('list', help='List tasks')
    list_parser.add_argument('--tag', type=str, default=None, help='Filter by tag')
    list_parser.add_argument('--pending', action='store_true', help='Show only pending tasks')
    list_parser.set_defaults(func=cmd_list)

    complete_parser = subparsers.add_parser('complete', help='Mark task as completed')
    complete_parser.add_argument('--id', type=int, required=True, help='Task ID to complete')
    complete_parser.set_defaults(func=cmd_complete)

    delete_parser = subparsers.add_parser('delete', help='Delete a task')
    delete_parser.add_argument('--id', type=int, required=True, help='Task ID to delete')
    delete_parser.set_defaults(func=cmd_delete)

    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
