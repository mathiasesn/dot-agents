#!/usr/bin/env python3
"""Regression tests for skills/learn-from-prs/scripts/dump.sh."""

import os
import signal
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

DUMP_SH = Path(__file__).resolve().parent / "dump.sh"

FAKE_GH = r"""#!/usr/bin/env bash
set -euo pipefail

cmd=${1:-}
sub=${2:-}
query=""
search=""
limit=""
repo=""

args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[$i]}" in
    -q|--jq) query="${args[$((i + 1))]:-}" ;;
    --search) search="${args[$((i + 1))]:-}" ;;
    -L|--limit) limit="${args[$((i + 1))]:-}" ;;
    -R|--repo) repo="${args[$((i + 1))]:-}" ;;
  esac
done

case "$cmd $sub" in
  "api user")
    jq -r "$query" <<< '{"login":"alice"}'
    ;;
  "pr list")
    if [ "${FAKE_GH_EXPECT_LIMIT:-}" != "" ] && [ "$limit" != "$FAKE_GH_EXPECT_LIMIT" ]; then
      echo "expected -L $FAKE_GH_EXPECT_LIMIT, got -L $limit" >&2
      exit 3
    fi
    if [ "${FAKE_GH_MODE:-}" = "fail_reviewed" ] && [[ "$search" == *"reviewed-by:"* ]]; then
      echo "HTTP 403: API rate limit exceeded" >&2
      exit 1
    fi
    if [ "${FAKE_GH_MODE:-}" = "null_author" ]; then
      if [[ "$search" == *"reviewed-by:"* ]]; then
        jq -r "$query" <<< '[{"number":102,"title":"Fix login","state":"MERGED","author":null},{"number":103,"title":"Empty login","state":"OPEN","author":{"login":""}}]'
      else
        jq -r "$query" <<< '[]'
      fi
    elif [ "${FAKE_GH_MODE:-}" = "multi_repo" ]; then
      if [[ "$search" != *"reviewed-by:"* ]]; then
        if [ "$repo" = "acme/one" ]; then
          jq -r "$query" <<< '[{"number":1,"title":"One","state":"MERGED","author":{"login":"alice"}}]'
        else
          jq -r "$query" <<< '[{"number":2,"title":"Two","state":"OPEN","author":{"login":"alice"}}]'
        fi
      else
        jq -r "$query" <<< '[]'
      fi
    else
      jq -r "$query" <<< '[{"number":1,"title":"First PR","state":"MERGED","author":{"login":"alice"}}]'
    fi
    ;;
  "pr view")
    if [ "${FAKE_GH_MODE:-}" = "fail_view" ]; then
      echo "HTTP 502" >&2
      exit 1
    fi
    if [ "${FAKE_GH_MODE:-}" = "kill_view" ]; then
      echo "# partial"
      kill "$(ps -o ppid= -p "$PPID" | tr -d ' ')" "$PPID"  # dump.sh, then its fetch subshell
      exit 1
    fi
    jq -r "$query" <<< '{"title":"PR","author":{"login":"alice"},"state":"MERGED","body":"body","reviews":[],"comments":[]}'
    ;;
  "api --paginate")
    jq -r "$query" <<< '[]'
    ;;
  *)
    echo "unexpected fake gh invocation: $*" >&2
    exit 2
    ;;
esac
"""


class DumpShTests(unittest.TestCase):
    def _run_dump(self, mode: str, repos: list[str], *, expect_limit: str = "1000", pre_create_index: bool = False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        bindir = root / "bin"
        outdir = root / "out"
        bindir.mkdir()
        outdir.mkdir()
        if pre_create_index:
            (outdir / "index.tsv").write_text("prev/repo\t9\tauthored\tme\tOPEN\tPrev\n")
            (outdir / "failed.txt").write_text("prev/repo#9\n")
        fake_gh = bindir / "gh"
        fake_gh.write_text(FAKE_GH)
        fake_gh.chmod(fake_gh.stat().st_mode | stat.S_IXUSR)

        env = os.environ.copy()
        env["PATH"] = f"{bindir}:{env['PATH']}"
        env["FAKE_GH_MODE"] = mode
        env["FAKE_GH_EXPECT_LIMIT"] = expect_limit

        proc = subprocess.run(
            ["bash", str(DUMP_SH), str(outdir), "2026-01-01", *repos],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc, outdir

    def test_failed_fresh_dump_does_not_publish_index(self):
        proc, outdir = self._run_dump("fail_reviewed", ["acme/widget"], pre_create_index=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(
            (outdir / "index.tsv").exists(),
            "failed dump.sh must not publish a partial index.tsv",
        )
        self.assertFalse((outdir / "failed.txt").exists())

    def test_failed_refresh_preserves_existing_index(self):
        proc, outdir = self._run_dump("fail_reviewed", ["acme/widget"], pre_create_index=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(
            (outdir / "index.tsv").read_text(),
            "prev/repo\t9\tauthored\tme\tOPEN\tPrev\n",
        )
        self.assertEqual((outdir / "failed.txt").read_text(), "prev/repo#9\n")

    def test_interrupted_fetch_removes_existing_index(self):
        proc, outdir = self._run_dump("kill_view", ["acme/widget"], pre_create_index=True)
        self.assertEqual(proc.returncode, -signal.SIGTERM, proc.stderr)
        self.assertFalse((outdir / "index.tsv").exists(), "old index.tsv must not describe half-written dumps")
        self.assertFalse((outdir / "failed.txt").exists())

    def test_failed_pr_fetch_is_listed(self):
        proc, outdir = self._run_dump("fail_view", ["acme/widget"], pre_create_index=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((outdir / "failed.txt").read_text(), "acme/widget#1\n")
        self.assertIn("failed=1", proc.stdout)

    def test_null_and_empty_author_preserve_index_columns(self):
        proc, outdir = self._run_dump("null_author", ["acme/widget"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [line.split("\t") for line in (outdir / "index.tsv").read_text().splitlines()]
        self.assertEqual(
            rows,
            [
                ["acme/widget", "102", "reviewed", "ghost", "MERGED", "Fix login"],
                ["acme/widget", "103", "reviewed", "", "OPEN", "Empty login"],
            ],
        )

    def test_multi_repo_happy_path_and_limit_1000(self):
        proc, outdir = self._run_dump(
            "multi_repo", ["acme/one", "acme/two"], expect_limit="1000", pre_create_index=True
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [line.split("\t") for line in (outdir / "index.tsv").read_text().splitlines()]
        self.assertEqual(
            rows,
            [
                ["acme/one", "1", "authored", "alice", "MERGED", "One"],
                ["acme/two", "2", "authored", "alice", "OPEN", "Two"],
            ],
        )
        self.assertEqual((outdir / "failed.txt").read_text(), "")
        self.assertFalse((outdir / "index.tsv.tmp").exists())
        self.assertFalse((outdir / "failed.txt.tmp").exists())
        self.assertTrue((outdir / "acme_one-1.txt").is_file())
        self.assertTrue((outdir / "acme_two-2.txt").is_file())


if __name__ == "__main__":
    unittest.main()
