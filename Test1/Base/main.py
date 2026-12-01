import argparse
import sys

from storage import add_task, complete_task, delete_task, list_tasks


def cmd_add(args):
    tags = args.tags.split(",") if args.tags else None
    task = add_task(args.title, tags)
    print(f"Added task {task.id}: \"{task.title}\"")


def cmd_list(args):
    tasks = list_tasks(tag=args.tag, pending_only=args.pending)
    if not tasks:
        print("No tasks found.")
        return
    for t in tasks:
        tag_str = ", ".join(t.tags) if t.tags else ""
        status = "[x]" if t.completed else "[ ]"
        print(f"{status} [{t.id}] {t.title} — tags: [{tag_str}]")


def cmd_complete(args):
    task = complete_task(args.id)
    if not task:
        print("Error: Task not found.", file=sys.stderr)
        sys.exit(1)
    print(f"Completed task {task.id}: \"{task.title}\"")


def cmd_delete(args):
    removed = delete_task(args.id)
    if not removed:
        print("Error: Task not found.", file=sys.stderr)
        sys.exit(1)
    print(f"Deleted task {args.id}.")


def main():
    parser = argparse.ArgumentParser(description="Task tracker CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_parser = subparsers.add_parser("add", help="Add a new task")
    add_parser.add_argument("title", help="Task title")
    add_parser.add_argument("--tags", default=None, help="Comma-separated tags (optional)")

    list_parser = subparsers.add_parser("list", help="List tasks")
    list_parser.add_argument("--tag", dest="tag", default=None, help="Filter by tag")
    list_parser.add_argument("--pending", action="store_true", help="Show only incomplete tasks")

    complete_parser = subparsers.add_parser("complete", help="Mark a task as completed")
    complete_parser.add_argument("--id", type=int, required=True, help="Task id to complete")

    delete_parser = subparsers.add_parser("delete", help="Delete a task")
    delete_parser.add_argument("--id", type=int, required=True, help="Task id to delete")

    args = parser.parse_args()

    if args.command == "add":
        cmd_add(args)
    elif args.command == "list":
        cmd_list(args)
    elif args.command == "complete":
        cmd_complete(args)
    elif args.command == "delete":
        cmd_delete(args)


if __name__ == "__main__":
    main()
