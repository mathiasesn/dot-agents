#!/usr/bin/env python3
"""Turn a Confluence release-test database read into a CSV file and one JSON file per tab.

Usage: python3 -I extract_rows.py <input> <out_dir>

<input> is either the saved getConfluenceContent result (JSON with data.body.value)
or the raw CSV text that the read returned.
"""

import csv
import io
import json
import os
import re
import sys
from collections import OrderedDict
from pathlib import Path


def load_body(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        sys.exit(f"Cannot read {path}: {e.strerror}")
    try:
        return json.loads(text)["data"]["body"]["value"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return text


def data_section(body: str) -> str:
    # The read has three sections: fields, views, data. Data is last; cells can
    # hold blank lines, so take everything from its header on.
    match = re.search(r"(?:^|\n)(_id,[^\r\n]*\r?\n)", body)
    if not match:
        sys.exit("No data section (a header that starts with '_id,') in the input.")
    return body[match.start(1) :]


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "untyped"


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    out_dir = Path(sys.argv[2])

    section = data_section(load_body(Path(sys.argv[1])))
    try:
        records = list(csv.reader(io.StringIO(section, newline=""), strict=True))
    except csv.Error as e:
        sys.exit(f"Invalid CSV: {e}")
    header, *records = records
    if not records:
        sys.exit("The data section has a header but no rows.")
    rows = []
    for record in records:
        row = dict(zip(header, record))
        if len(record) != len(header):
            sys.exit(
                f"Row {row.get('ID') or row.get('_id') or '?'} has a different number of cells than the header; check the CSV."
            )
        # Some cells use a bare \r as the line break; make them all \n.
        for key, value in row.items():
            row[key] = value.replace("\r\n", "\n").replace("\r", "\n")
        rows.append(row)

    ids = [row.get("ID", "").strip() for row in rows]
    empty = [row["_id"] for row, row_id in zip(rows, ids) if not row_id]
    dupes = sorted({row_id for row_id in ids if row_id and ids.count(row_id) > 1})
    if empty or dupes:
        sys.exit(
            f"Bad IDs. Rows without an ID (_id): {empty}. IDs used more than once: {dupes}."
        )

    groups: "OrderedDict[str, list]" = OrderedDict()
    for row in rows:
        groups.setdefault(row.get("Type") or "Untyped", []).append(row)
    parent = out_dir
    while not parent.exists():
        parent = parent.parent
    name_max = os.pathconf(parent, "PC_NAME_MAX")
    path_max = os.pathconf(parent, "PC_PATH_MAX")
    slugs = {}
    for type_name in groups:
        s = slug(type_name)
        filename = f"group-{s}.json"
        if (name_max != -1 and len(os.fsencode(filename)) > name_max) or (
            path_max != -1 and len(os.fsencode(out_dir / filename)) >= path_max
        ):
            sys.exit(f"Group filename for type {type_name!r} is too long.")
        if s in slugs:
            sys.exit(
                f"Types {slugs[s]!r} and {type_name!r} both map to group-{s}.json; rename one."
            )
        slugs[s] = type_name

    out_dir.mkdir(parents=True, exist_ok=True)
    # Group files from an earlier run would otherwise look current.
    for old in out_dir.glob("group-*.json"):
        old.unlink()
    with open(out_dir / "release-test.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    for type_name, group in groups.items():
        (out_dir / f"group-{slug(type_name)}.json").write_text(
            json.dumps(
                {"type": type_name, "rows": group}, indent=2, ensure_ascii=False
            ),
            encoding="utf-8",
        )

    print(f"{len(rows)} rows -> {out_dir / 'release-test.csv'}")
    for type_name, group in groups.items():
        ids = ", ".join(r["ID"] for r in group)
        print(f"group-{slug(type_name)}.json  {type_name}: {len(group)} rows ({ids})")


if __name__ == "__main__":
    main()
