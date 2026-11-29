#!/usr/bin/env python3
"""todo: a tiny task-list CLI (stdlib only). Data file: $TODO_FILE or ~/.todo.json."""
import argparse, json, os, sys

PATH = os.environ.get("TODO_FILE", os.path.expanduser("~/.todo.json"))


def load():
    try:
        with open(PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(items):
    with open(PATH, "w") as f:
        json.dump(items, f)


def parse_args(argv):
    p = argparse.ArgumentParser(prog="todo")
    s = p.add_subparsers(dest="cmd", required=True)
    a = s.add_parser("add"); a.add_argument("text")
    s.add_parser("list").add_argument("--json", action="store_true")
    d = s.add_parser("done"); d.add_argument("id", type=int)
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv if argv is not None else sys.argv[1:])
    items = load()
    if args.cmd == "add":
        items.append({"id": len(items) + 1, "text": args.text, "done": False})
        save(items)
        print(f"added #{len(items)}")
    elif args.cmd == "list":
        if args.json:
            print(json.dumps(items))
        else:
            for i in items:
                print(f"[{'x' if i['done'] else ' '}] {i['id']} {i['text']}")
    elif args.cmd == "done":
        for i in items:
            if i["id"] == args.id:
                i["done"] = True
                save(items)
                print(f"completed #{args.id}")
                return 0
        print(f"no task #{args.id}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
