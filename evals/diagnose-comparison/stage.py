"""Stage the frozen inputs of the three-way diagnose comparison.

Usage: python -I evals/diagnose-comparison/stage.py NEW_DIRECTORY

Offline; git is the only subprocess. Everything is built in NEW_DIRECTORY.incomplete, renamed
once the checks on the files on disk pass, and described by a JSON manifest on stdout.
A tree digest is the SHA-256 of one "<octal mode> <file SHA-256> <path>\n" line per file, by path.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

COMMIT = "32e765744d2bc7c35129b47284eebb564076d208"
TREE = "d88d968e0f95e770e65361808ad2ad2eb84ba1fd"  # skills/diagnose
SKILL_SHA256 = "51fe0079112cfdcfe1d7b1368c0ea438891c69aa40a98974ac920923750379c4"
SHORTER_SHA256 = "27b6d58a14c498146077da95462ba2b3a5b9712b977c36cb387801969856d6a9"
CASES = (
    "diagnose-001-slow-import",
    "diagnose-003-wrong-office",
    "diagnose-006-missing-orders",
    "diagnose-009-negative-question",
)
CASE_COUNT = 14
SEARCH_PATHS = (".claude", ".codex", ".agents", ".gemini", ".pi", ".pi/agent", ".config/opencode")
HOME_VARS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR")  # as in scripts/sync.py
EVALS = "evals/evals.json"
HERE = Path(__file__).resolve().parent


def check(ok, why):
    if not ok:
        sys.exit(f"refused: {why}")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(*args, why):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_LAZY_FETCH": "1"}
    command = ["git", "--no-replace-objects", "-c", f"core.hooksPath={os.devnull}", "-C", HERE, *args]
    run = subprocess.run(command, env=env, capture_output=True, check=False)
    check(run.returncode == 0, why)
    return run.stdout


def export():
    """The pinned skill as {path: (mode, bytes)}, read from Git objects only."""
    git("rev-parse", "--verify", f"{COMMIT}^{{commit}}", why=f"pinned commit {COMMIT} is missing")
    tree = git("rev-parse", "--verify", f"{COMMIT}:skills/diagnose", why="pinned commit has no skills/diagnose tree").decode().strip()
    check(tree == TREE, f"skills/diagnose tree is {tree}, expected {TREE}")
    files = {}
    for entry in git("ls-tree", "-r", "-z", "--full-tree", TREE, why=f"pinned tree {TREE} is missing").split(b"\0")[:-1]:
        meta, name = entry.split(b"\t", 1)
        mode, _, oid = meta.decode().split()
        check(mode in ("100644", "100755"), f"pinned tree has a symlink or submodule: {name.decode()!r}")
        files[name.decode()] = (int(mode, 8) & 0o777, git("cat-file", "blob", oid, why=f"pinned blob {oid} is missing"))
    return files


def reorder(raw):
    """evals.json with the pilot cases first; the stable sort keeps the rest in order."""
    data = json.loads(raw)
    ids = [case.get("id") for case in data["evals"]]
    check(len(ids) == CASE_COUNT, f"expected {CASE_COUNT} cases, found {len(ids)}")
    check(None not in ids, "a case has no ID")
    check(len(set(ids)) == len(ids), "duplicate case IDs")
    missing = [i for i in CASES if i not in ids]
    check(not missing, f"missing case IDs: {', '.join(missing)}")
    data["evals"].sort(key=lambda case: CASES.index(case["id"]) if case["id"] in CASES else len(CASES))
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def cases(raw):
    """(other top-level fields, ordered IDs, case by ID) of an evals.json."""
    data = json.loads(raw)
    rows = data.pop("evals")
    return data, [case["id"] for case in rows], {case["id"]: json.dumps(case) for case in rows}


def snapshot(root):
    files = {}
    for path in root.rglob("*"):
        check(not path.is_symlink(), f"symlink in staged tree: {path.name!r}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = (path.stat().st_mode & 0o777, path.read_bytes())
    return files


def verify(disk, trees):
    controls, current, shorter = disk.values()
    differ = {p for p in current.keys() | shorter.keys() if current.get(p) != shorter.get(p)} - {"SKILL.md"}
    check(not differ, f"arms differ beyond SKILL.md: {', '.join(sorted(differ))}")
    check(disk == trees, "staged files differ from what was written")
    top, ids, by_id = cases(controls[EVALS][1])
    order = [*CASES, *(i for i in ids if i not in CASES)]
    for arm in (current, shorter):
        check(cases(arm[EVALS][1]) == (top, order, by_id), "staged cases differ from the source")
        check(not any(p.startswith("evals/tests/") for p in arm), "evals/tests reached an arm")


def manifest(disk):
    controls, current, shorter = disk.values()

    def tree(files):
        return sha("".join(f"{mode:o} {sha(data)} {path}\n" for path, (mode, data) in sorted(files.items())).encode())

    def arm(files):
        skill = files["SKILL.md"][1]
        return {"skill_md_sha256": sha(skill), "skill_md_bytes": len(skill), "tree_sha256": tree(files)}

    return {
        "source_commit": COMMIT,
        "source_tree": TREE,
        "controls": {"tree_sha256": tree(controls)},
        "arms": {"current": arm(current), "shorter": arm(shorter)},
        "evals_json": {"source_sha256": sha(controls[EVALS][1]), "staged_sha256": sha(current[EVALS][1])},
        "case_ids": cases(current[EVALS][1])[1],
    }


def main():
    check(len(sys.argv) == 2, "usage: python -I evals/diagnose-comparison/stage.py NEW_DIRECTORY")
    # A relative path hides the links in the current directory.
    check(os.path.isabs(sys.argv[1]), f"destination is not an absolute path: {sys.argv[1]!r}")
    check(not os.path.lexists(Path(sys.argv[1])), f"destination exists: {sys.argv[1]!r}")
    dest = Path(os.path.realpath(sys.argv[1]))
    listing = git("worktree", "list", "--porcelain", "-z", why="not inside a Git repository").decode()
    homes = [Path.home() / p for p in SEARCH_PATHS]
    homes += [Path(os.path.abspath(os.path.expanduser(os.environ[name]))) for name in HOME_VARS if os.environ.get(name)]
    roots = [*homes, *(home / name for home in homes for name in ("skill", "skills"))]
    roots += [Path(f.removeprefix("worktree ")) for f in listing.split("\0") if f.startswith("worktree ")]
    typed = Path(os.path.abspath(sys.argv[1]))  # a link can hide the folder's name, so check both paths
    for root in roots:
        inside = typed.is_relative_to(root) or dest.is_relative_to(os.path.realpath(root))
        check(not inside, f"destination is inside the repo or a skill search path: {str(root)!r}")
    check(not {"skill", "skills"} & {*typed.parts, *dest.parts}, "destination is under a skill or skills folder")

    source = export()
    mode, skill = source["SKILL.md"]
    check(sha(skill) == SKILL_SHA256, "pinned SKILL.md has another digest")
    candidate = HERE / "shorter.md"
    check(candidate.is_file() and not candidate.is_symlink(), "shorter.md is missing or is a symlink")
    shorter = candidate.read_bytes()
    check(sha(shorter) == SHORTER_SHA256, "shorter.md does not match SHORTER_SHA256")
    frontmatter = skill[: skill.index(b"\n---\n") + 5]
    check(shorter.startswith(frontmatter), "shorter.md frontmatter differs from the pinned SKILL.md")

    current = {p: f for p, f in source.items() if not p.startswith("evals/tests/")}
    current[EVALS] = (source[EVALS][0], reorder(source[EVALS][1]))
    trees = {
        "controls/diagnose": source,
        "current/diagnose": current,
        "shorter/diagnose": current | {"SKILL.md": (mode, shorter)},
    }
    work = dest.with_name(dest.name + ".incomplete")
    work.mkdir(mode=0o700)
    work.chmod(0o700)
    for name, files in trees.items():
        for relative, (file_mode, data) in files.items():
            path = work / name / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(file_mode)
    disk = {name: snapshot(work / name) for name in trees}
    verify(disk, trees)
    work.rename(dest)
    print(json.dumps(manifest(disk), indent=2))


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        sys.exit(f"refused: {error}")
