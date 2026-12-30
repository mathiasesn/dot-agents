#!/usr/bin/env python3
"""Measure which reviewers contribute unique verified findings in full-review.

Usage: contributions.py record --dir DIR < run.json
       contributions.py report [--decisions PATH] [--runs FILE ...]

record writes one private run file into DIR. report reads only the files named and
prints aggregate counts.
"""

import argparse
import json
import os
import re
import secrets
import stat
import sys
from collections import Counter

REVIEWERS = ("ocr", "code-review", "security", "context", "live", "codex")
CALLERS = ("standalone", "ship", "review-pr", "address", "orchestrate", "other")
PHASES = {"initial": "Primary", "follow-up": "Later round", "fix": "Later round", "unknown": "Unknown phase"}
ROUTES = ("small-docs", "small-other", "full", "caller-selected", "unknown")
STATES = ("ok", "note", "failed", "skipped", "launched")
COMPLETED = ("ok", "note")
ATTEMPTED = ("ok", "note", "failed", "launched")
REASONS = ("small-diff", "untrusted-pr", "fix-round", "replayed-start", "not-installed", "not-logged-in", "caller-left-out", "other")
MEASURES = ("duration_s", "cost_usd")
MODEL = re.compile(r"[a-z0-9._-]{1,64}")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
FLAGS = {"verify_failed": "Verification failed", "proof_check_failed": "Proof check failed", "second_look_failed": "Second look failed"}
SEMGREP = ("ok", "failed", "skipped", "unknown")
SEVERITIES = ("critical", "high", "medium", "low", "nit", "unknown")
BUCKETS = {"main": "Verified", "preexisting": "Pre-existing", "unverified": "Unresolved", "dropped": "Refuted"}
VERDICTS = ("PROVEN", "CONFIRMED", "REFUTED", "UNVERIFIED", "NOT REPRODUCED")
REGRESSIONS = ("yes", "no", "unknown")
MODES = ("fix", "draft", "ship", "address")
DECISIONS = ("applied", "rejected", "pushed back", "deferred")
VERIFIED = ("confirmed", "live", "unverified", "none")
RUN_ID = re.compile(r"[0-9a-f]{32}")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's message repeats the argument, which may be reviewed text.
        self.exit(2, f"{self.format_usage()}error: invalid arguments\n")


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def parse(data):
    return json.loads(data.decode("utf-8"))


def pick(obj, key, allowed, default=None):
    value = obj.get(key, default)
    if value not in allowed:
        raise ValueError(key)
    return value


def positive(value, field):
    if type(value) is not int or value < 1:
        raise ValueError(field)
    return value


def is_amount(value):
    return type(value) in (int, float) and 0 <= value <= sys.float_info.max


def validate(data, stored):
    if not isinstance(data, dict):
        raise ValueError("record")
    if stored and (type(data.get("version")) is not int or data["version"] != 1):
        raise ValueError("version")
    run_id = data.get("run_id")
    if not stored and "run_id" not in data:
        run_id = secrets.token_hex(16)
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("run_id")
    record = {
        "version": 1,
        "run_id": run_id,
        "caller": pick(data, "caller", CALLERS, "other"),
        "phase": pick(data, "phase", tuple(PHASES), "unknown"),
        "route": pick(data, "route", ROUTES, "unknown"),
        "semgrep": pick(data, "semgrep", SEMGREP, "unknown"),
    }
    if "round" in data:
        record["round"] = positive(data["round"], "round")
    for flag in FLAGS:
        record[flag] = data.get(flag, False)
        if type(record[flag]) is not bool:
            raise ValueError(flag)

    entries = data.get("reviewers")
    if not isinstance(entries, dict) or set(entries) - set(REVIEWERS):
        raise ValueError("reviewers")
    record["reviewers"] = {}
    for key in REVIEWERS:
        if key not in entries:
            record["reviewers"][key] = {"state": "unobserved"}
            continue
        entry = entries[key]
        if not isinstance(entry, dict):
            raise ValueError("reviewers")
        state = pick(entry, "state", (*STATES, "unobserved") if stored else STATES)
        clean = record["reviewers"][key] = {"state": state}
        if "reason" in entry:
            if state != "skipped":
                raise ValueError("reason")
            clean["reason"] = pick(entry, "reason", REASONS)
        if "model" in entry:
            model = entry["model"]
            if state not in ATTEMPTED or not isinstance(model, str) or not MODEL.fullmatch(model):
                raise ValueError("model")
            clean["model"] = model
        if "effort" in entry:
            if state not in ATTEMPTED:
                raise ValueError("effort")
            clean["effort"] = pick(entry, "effort", EFFORTS)
        for field in MEASURES:
            if field in entry:
                if not is_amount(entry[field]):
                    raise ValueError(field)
                clean[field] = entry[field]

    items = data.get("findings")
    if not isinstance(items, list):
        raise ValueError("findings")
    findings, conflicted = {}, set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("findings")
        names = item.get("raised_by")
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise ValueError("raised_by")
        finding = {
            "id": positive(item.get("id"), "id"),
            "number": None if item.get("number") is None else positive(item["number"], "number"),
            "raised_by": sorted({name if name in REVIEWERS else "unknown" for name in names}),
            "severity": pick(item, "severity", SEVERITIES, "unknown"),
            "bucket": pick(item, "bucket", tuple(BUCKETS)),
            "verdict": pick(item, "verdict", VERDICTS),
            "regression": pick(item, "regression", REGRESSIONS, "unknown"),
        }
        bucket, verdict, regression = finding["bucket"], finding["verdict"], finding["regression"]
        if (
            (bucket == "main" and not (verdict == "CONFIRMED" or (verdict == "PROVEN" and regression != "no")))
            or (bucket == "preexisting" and not (verdict == "PROVEN" and regression == "no"))
            or (bucket == "dropped" and (verdict != "REFUTED" or finding["number"] is not None))
            or (bucket != "dropped" and verdict == "REFUTED")
        ):
            raise ValueError("bucket")
        if finding["id"] in findings:
            if not stored:
                raise ValueError("id")
            if finding != findings[finding["id"]]:
                conflicted.add(finding["id"])
        findings[finding["id"]] = finding
    for key in conflicted:
        del findings[key]
    numbers = [f["number"] for f in findings.values() if f["number"] is not None]
    if len(numbers) != len(set(numbers)):
        raise ValueError("number")
    record["findings"] = findings
    return record, conflicted


def record_run(directory):
    try:
        data = parse(sys.stdin.buffer.read())
    except (ValueError, RecursionError):
        fail("stdin: not UTF-8 JSON")
    try:
        record, _ = validate(data, stored=False)
    except ValueError as error:
        fail(f"invalid field: {error}")
    record["findings"] = [record["findings"][key] for key in sorted(record["findings"])]
    content = (json.dumps(record) + "\n").encode()
    name = f"review-{record['run_id']}.json"
    try:
        # A trailing slash would make O_NOFOLLOW follow a symlinked directory.
        parent = os.open(directory.rstrip("/") or directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        fail("--dir: not a usable directory")
    info = os.fstat(parent)
    if info.st_uid != os.getuid() or info.st_mode & stat.S_IWOTH:
        fail("--dir: not owned by you, or world-writable")
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    except FileExistsError:
        try:
            old = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with open(old, "rb") as file:
                same = file.read(len(content) + 1) == content
        except OSError:
            same = False
        if not same:
            fail("run_id: a different file is already there")
    except OSError:
        fail("--dir: cannot create the record")
    else:
        try:
            with open(fd, "wb") as file:
                os.fchmod(file.fileno(), 0o600)
                file.write(content)
        except OSError:
            os.unlink(name, dir_fd=parent)
            fail("--dir: cannot write the record")
    print(f"Run ID: {record['run_id']}\nRun record: {os.path.join(directory, name)}")


def read_lines(path, option):
    try:
        with open(path, "rb") as file:
            yield from file
    except OSError:
        fail(f"{option}: cannot read an input file")


def load_runs(paths):
    versions, counts = {}, Counter()
    for path in paths:
        try:
            loaded = validate(parse(b"".join(read_lines(path, "--runs"))), stored=True)
        except (ValueError, RecursionError):
            counts["malformed"] += 1
            continue
        seen = versions.setdefault(loaded[0]["run_id"], [])
        if loaded in seen:
            counts["replayed"] += 1
        else:
            seen.append(loaded)
    kept = {key: seen[0] for key, seen in versions.items() if len(seen) == 1}
    counts["conflicts"] = len(versions) - len(kept) + sum(len(conflicted) for _, conflicted in kept.values())
    return {key: record for key, (record, _) in kept.items()}, counts


def load_decisions(path):
    plain, by_id, counts = [], {}, Counter()
    for line in read_lines(path, "--decisions"):
        if not line.strip():
            continue
        counts["rows"] += 1
        try:
            row = parse(line)
            if not isinstance(row, dict):
                raise ValueError("row")
            content = json.dumps({k: v for k, v in row.items() if k not in ("date", "repo")}, sort_keys=True)
        except (ValueError, RecursionError):
            counts["malformed"] += 1
            continue
        key = row.get("decision_id")
        if not isinstance(key, str) or not key:
            plain.append(row)
            continue
        versions = by_id.setdefault(key, {})
        if content in versions:
            counts["replayed"] += 1
        else:
            versions[content] = row
    for versions in by_id.values():
        if len(versions) == 1:
            plain.extend(versions.values())
        else:
            counts["conflicts"] += 1
    return plain, counts


def reporters(record, finding):
    names = finding["raised_by"]
    complete = all(record["reviewers"].get(name, {}).get("state") in COMPLETED for name in names)
    return names if complete else []


def incomplete(record):
    return (
        any(entry["state"] in ("failed", "launched", "unobserved") for entry in record["reviewers"].values())
        or any(record[flag] for flag in FLAGS)
        or record["semgrep"] == "failed"
    )


def tally(findings):
    counts = Counter()
    for finding, who in findings:
        counts["Merged"] += 1
        counts[BUCKETS[finding["bucket"]]] += 1
        counts["Shared"] += len(who) > 1
        counts["Unattributed"] += not who
        if finding["bucket"] == "main":
            counts[finding["verdict"]] += 1
            if who:
                counts["Shared verified" if len(who) > 1 else "Unique verified"] += 1
    return counts


def table(header, rows):
    lines = ["| " + " | ".join(str(cell) for cell in row) + " |" for row in (header, ["---"] * len(header), *rows)]
    return ["", *lines]


def measure(entries, field):
    values = [float(entry[field]) for entry in entries if field in entry]
    total = f"{sum(values):.6f}".rstrip("0").rstrip(".") if values else "unknown"
    return f"{total} ({len(values)}/{len(entries)})"


def cohort_lines(runs):
    cohorts = {}
    for record in runs:
        panel = "+".join(k for k in REVIEWERS if record["reviewers"][k]["state"] in ATTEMPTED) or "none"
        key = (PHASES[record["phase"]], record["caller"], record["route"], panel, incomplete(record))
        cohorts.setdefault(key, []).append(record)
    order = list(PHASES.values())
    lines = []
    for key in sorted(cohorts, key=lambda k: (order.index(k[0]), k[1:])):
        group, caller, route, panel, partial = key
        members = cohorts[key]
        lines += ["", f"## {group} · {caller} · {route} · panel {panel}{' (partial)' if partial else ''}", "", f"Runs: {len(members)}"]
        failures = {label: sum(r[flag] for r in members) for flag, label in FLAGS.items()}
        failures["Semgrep failed"] = sum(r["semgrep"] == "failed" for r in members)
        failures["Security ran without Semgrep"] = sum(
            r["semgrep"] == "skipped" and r["reviewers"]["security"]["state"] in COMPLETED for r in members
        )
        lines += [f"{label}: {n}" for label, n in failures.items() if n]
        findings = [(f, reporters(r, f)) for r in members for f in r["findings"].values()]

        columns = ("Shared", "Shared verified", "Unique verified", "Refuted", "Unresolved", "Pre-existing")
        rows, unique = [], []
        for name in REVIEWERS:
            entries = [r["reviewers"][name] for r in members]
            states = Counter(entry["state"] for entry in entries)
            attempted = [entry for entry in entries if entry["state"] in ATTEMPTED]
            mine = [(f, who) for f, who in findings if name in who]
            got = tally(mine)
            rows.append([
                name, len(attempted), states["ok"] + states["note"], states["note"], states["skipped"], states["failed"],
                states["launched"], states["unobserved"], len(mine), *(got[c] for c in columns),
                *(measure(attempted, field) for field in MEASURES),
            ])
            by_severity = Counter(f["severity"] for f, who in mine if f["bucket"] == "main" and len(who) == 1)
            unique.append([name, *(by_severity[s] for s in SEVERITIES)])
        lines += table(
            ["Reviewer", "Attempted", "Completed", "Notes", "Skipped", "Failed", "Unknown", "Not observed", "Reported", *columns,
             "Reviewer runtime (s)", "Reviewer cost (USD)"],
            rows,
        )
        columns = ("Merged", "Verified", "Unique verified", "Refuted", "Unresolved", "Pre-existing")
        by_severity = {s: tally([pair for pair in findings if pair[0]["severity"] == s]) for s in SEVERITIES}
        lines += table(["Severity", *columns], [[s, *(got[c] for c in columns)] for s, got in by_severity.items()])
        lines += ["", "### Unique verified by severity"]
        lines += table(["Reviewer", *SEVERITIES], unique)

        if any("model" in entry or "effort" in entry for r in members for entry in r["reviewers"].values()):
            groups = {}
            for r in members:
                for name, entry in r["reviewers"].items():
                    if entry["state"] in ATTEMPTED:
                        used = (REVIEWERS.index(name), entry.get("model", "unknown"), entry.get("effort", "unknown"))
                        groups.setdefault(used, []).append((r, entry))
            columns = ("Verified", "Unique verified", "Refuted")
            rows = []
            for (position, model, effort), pairs in sorted(groups.items()):
                name = REVIEWERS[position]
                entries = [entry for _, entry in pairs]
                mine = [(f, who) for r, _ in pairs for f in r["findings"].values() if name in (who := reporters(r, f))]
                got = tally(mine)
                rows.append([
                    name, model, effort, len(entries), sum(entry["state"] in COMPLETED for entry in entries), len(mine),
                    *(got[c] for c in columns), *(measure(entries, field) for field in MEASURES),
                ])
            lines += ["", "### By reviewer model and effort"]
            lines += table(
                ["Reviewer", "Model", "Effort", "Attempted", "Completed", "Reported", *columns, "Runtime (s)", "Cost (USD)"],
                rows,
            )
    return lines


def label(row, key, allowed):
    value = row.get(key)
    if value is None:
        return "missing"
    return value if value in allowed else "other"


def comparable(row, key, shown):
    return json.dumps(row[key], sort_keys=True) if shown == "other" else shown


def decision_label(row):
    if row.get("decision") == "fix":
        return "applied", "applied (legacy fix)"
    if row.get("mode") == "address" and row.get("decision") == "skipped" and row.get("category") != "status":
        return "deferred", "deferred"
    decision = label(row, "decision", DECISIONS)
    if decision == "applied" and row.get("mode") == "ship" and row.get("via") in ("auto", "asked"):
        return decision, f"applied ({row['via']})"
    return comparable(row, "decision", decision), decision


def source_names(row):
    sources = row.get("sources")
    if not isinstance(sources, list) or not sources:
        sources = [row["source"]] if row.get("source") else []
    names = set()
    for source in sources:
        name = re.sub(r"^full-review\s*[ :/·-]\s*", "", source) if isinstance(source, str) else None
        names.add(name if name in REVIEWERS else "other source")
    return names


def resolve(refs, index):
    if not isinstance(refs, list) or not refs:
        return None
    keys = set()
    for ref in refs:
        if not isinstance(ref, dict) or not isinstance(ref.get("run_id"), str) or type(ref.get("number")) is not int:
            return None
        key = (ref["run_id"], ref["number"])
        if key not in index:
            return None
        keys.add(key)
    return frozenset(keys)


def decision_lines(rows, runs):
    index = {
        (run_id, f["number"]): reporters(record, f)
        for run_id, record in runs.items()
        for f in record["findings"].values()
        if f["number"] is not None
    }
    have, usable, sources, counts = Counter(), Counter(), Counter(), Counter()
    history, linked, dispositions, vague, conflicted = Counter(), {}, {}, set(), set()
    for row in rows:
        mode, severity = label(row, "mode", MODES), label(row, "severity", SEVERITIES)
        disposition, decision = decision_label(row)
        names = source_names(row)
        sources.update(names)
        have["sources"] += bool(names)
        usable["sources"] += bool(names) and "other source" not in names
        have["verified"] += row.get("verified") is not None
        usable["verified"] += row.get("verified") in VERIFIED
        for field, key in (("runtime", "duration_s"), ("cost", "cost_usd")):
            have[field] += key in row
            usable[field] += is_amount(row.get(key))
        refs = row.get("review_refs")
        had_refs = refs not in (None, [])
        have["run and finding link"] += had_refs
        keys = resolve(refs, index)
        if keys is None:
            counts["unlinked"] += 1
            counts["unresolved"] += had_refs
            history[mode, decision, severity] += 1
            continue
        usable["run and finding link"] += 1
        slot = comparable(row, "mode", mode)
        if mode not in MODES:
            vague |= keys
        for key in keys:
            dispositions.setdefault(key, {}).setdefault(slot, set()).add(disposition)
        versions = linked.setdefault((keys, slot, disposition), set())
        version = (mode, decision, severity, comparable(row, "severity", severity))
        counts["replayed"] += version in versions
        versions.add(version)
        if len(versions) > 1:
            conflicted |= {(key, slot) for key in keys}

    for key, slots in dispositions.items():
        clash = key in vague and len(set().union(*slots.values())) > 1
        conflicted |= {(key, slot) for slot, seen in slots.items() if clash or len(seen) > 1}
    counts["conflicts"] = len({key for key, _ in conflicted})
    overall, by_reviewer = Counter(), Counter()
    for (keys, slot, _), versions in linked.items():
        if any((key, slot) in conflicted for key in keys):
            counts["left out"] += len(versions)
            continue
        ((mode, decision, severity, _),) = versions
        overall[mode, decision, severity] += 1
        for name in {name for key in keys for name in index[key]}:
            by_reviewer[name, mode, decision] += 1

    fields = ("sources", "verified", "participation", "run and finding link", "runtime", "cost")
    lines = ["", "## Decision log coverage"]
    lines += table(["Field", "Rows with it", "Usable rows"], [[f, have[f], usable[f]] for f in fields])
    lines += table(["Source", "Rows"], [[s, sources[s]] for s in (*REVIEWERS, "other source") if sources[s]])
    lines += ["", "Draft mode: applied means included in the review and rejected means dropped from it, not fixed or refuted."]
    if counts["unresolved"]:
        lines.append(f"Unresolved references: {counts['unresolved']}")
    if counts["left out"]:
        lines.append(f"Linked decisions left out because of a conflict: {counts['left out']}")
    for heading, decided in (("Decisions in history (not linked)", history), ("Decisions linked to findings", overall)):
        lines += ["", f"## {heading}"]
        lines += table(["Mode", "Decision", "Severity", "Count"], [[*key, n] for key, n in sorted(decided.items())])
    lines += ["", "## Linked decisions by reviewer"]
    lines += table(["Reviewer", "Mode", "Decision", "Count"], [[*key, n] for key, n in sorted(by_reviewer.items())])
    return lines, counts


def report(decisions_path, run_paths):
    runs, run_counts = load_runs(run_paths or [])
    rows, row_counts = load_decisions(decisions_path) if decisions_path is not None else ([], Counter())
    decided, link_counts = decision_lines(rows, runs) if decisions_path is not None else ([], Counter())
    findings = [(f, reporters(r, f)) for r in runs.values() for f in r["findings"].values()]
    total = tally(findings)
    partial_runs = sum(incomplete(r) for r in runs.values())
    malformed = run_counts["malformed"] + row_counts["malformed"]
    conflicts = run_counts["conflicts"] + row_counts["conflicts"] + link_counts["conflicts"]

    def of_runs(value):
        return value if run_paths else "unknown"

    def of_rows(value):
        return value if decisions_path is not None else "unknown"

    summary = {
        "Runs": of_runs(len(runs)),
        "Incomplete runs": of_runs(partial_runs),
        "Unattributed findings": of_runs(total["Unattributed"]),
        "Unlinked decisions": of_rows(link_counts["unlinked"]),
        "Malformed records": malformed,
        "Conflicts": conflicts,
        "Replayed runs": of_runs(run_counts["replayed"]),
        "Replayed decisions": of_rows(row_counts["replayed"] + link_counts["replayed"]),
        "Merged findings": of_runs(total["Merged"]),
        "Verified": of_runs(total["Verified"]),
        "Proven": of_runs(total["PROVEN"]),
        "Confirmed (non-behavioral)": of_runs(total["CONFIRMED"]),
        "Shared verified": of_runs(total["Shared verified"]),
        "Unique verified": of_runs(total["Unique verified"]),
        "Refuted": of_runs(total["Refuted"]),
        "Unresolved": of_runs(total["Unresolved"]),
        "Pre-existing": of_runs(total["Pre-existing"]),
        "Decision rows": of_rows(row_counts["rows"]),
        "Usable decisions": of_rows(len(rows)),
    }
    lines = [f"{name}: {value}" for name, value in summary.items()]
    if not runs and not rows:
        lines += ["", "Empty sample: nothing usable in the supplied input."]
    if partial_runs or malformed or conflicts or total["Unattributed"] or link_counts["unlinked"]:
        lines += ["", "Partial sample: some of the supplied data is incomplete, unusable or unlinked."]
    lines += cohort_lines(runs.values()) + decided
    lines += [
        "",
        "## Limits",
        "",
        "- Only the supplied records are counted. Interrupted sessions that saved no record are missing.",
        "- A repeated issue across runs is not linked.",
        "- Each logged decision counts once, so a finding in two decisions that cover different findings counts in both, even when their severities differ.",
        "- Different outcomes in different modes, such as deferred in ship and applied in fix, each count. Within one mode, or when a mode is missing or unrecognised, they are a conflict.",
        "- A planned skip does not make a run incomplete; each section's panel shows who ran.",
        "- Unique means the sole observed reporter, not that removing that reviewer would cause a miss.",
    ]
    if "### By reviewer model and effort" in lines:
        lines.append(
            "- Rows by model and effort are not like for like: the live tester uses Opus only for web UI diffs and live checks that drive a browser, a name such as opus covers every version behind it, and codex names the agent that relays Codex's findings."
        )
    print("\n".join(lines))


def main():
    parser = Parser(description=__doc__.splitlines()[0], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    record = commands.add_parser("record", help="validate a run from stdin and save it", allow_abbrev=False)
    record.add_argument("--dir", required=True, help="existing private directory for the run file")
    reporting = commands.add_parser("report", help="summarize run files and a decision log", allow_abbrev=False)
    reporting.add_argument("--decisions", action="append", help="decision log (JSONL)")
    reporting.add_argument("--runs", nargs="+", action="extend", help="run files written by record")
    args = parser.parse_args()
    if args.command == "record":
        record_run(args.dir)
    elif args.decisions is None and args.runs is None:
        reporting.error("no input")
    elif args.decisions and len(args.decisions) > 1:
        reporting.error("more than one decision log")
    else:
        report(args.decisions[0] if args.decisions else None, args.runs)


if __name__ == "__main__":
    main()
