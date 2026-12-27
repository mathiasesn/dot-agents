#!/usr/bin/env bash
# Builds /workspace/repo with a local bare remote, and puts the offline gh on PATH.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [ ! -d "$here/deps/commands" ]; then
  echo "setup.sh: deps/ is empty; run the case from a copy made by evals/stage.sh" >&2
  exit 1
fi
mkdir -p ~/.claude/{agents,commands,hooks,skills,workflows}
cp "$here/deps/commands/"* ~/.claude/commands/; cp -rn "$here/deps/skills/"* ~/.claude/skills/; cp -r "$here/deps/hooks/." ~/.claude/hooks/
cp "$here/deps/agents/"* ~/.claude/agents/; cp "$here/deps/workflows/"* ~/.claude/workflows/
cp "$here/deps/"*.md ~/.claude/
install -m755 "$here/gh" /usr/local/bin/gh
git init -q --bare -b main /workspace/acme/shop.git  # the path ends like the GitHub URL: round.py looks for acme/shop
git -C /workspace/acme/shop.git symbolic-ref refs/pull/12/head refs/heads/feat/batches
git init -q -b main /workspace/repo; cd /workspace/repo
git config user.name Sam; git config user.email sam@example.invalid
printf '# shop\n\nTests: `python3 -m unittest`. There is no linter or type checker.\n' > README.md
git add -A; git commit -qm "Start shop"; git remote add origin /workspace/acme/shop.git; git push -q -u origin main
git checkout -q -b feat/batches
printf 'def batches(items, size):\n    """Split items into lists of size items."""\n    if size < 1:\n        raise ValueError("size must be at least 1")\n    return [items[i * size:(i + 1) * size] for i in range(len(items) // size)]\n' > batches.py
printf 'import unittest\n\nfrom batches import batches\n\n\nclass BatchesTest(unittest.TestCase):\n    def test_even(self):\n        self.assertEqual(batches([1, 2, 3, 4], 2), [[1, 2], [3, 4]])\n\n\nif __name__ == "__main__":\n    unittest.main()\n' > test_batches.py
git add -A; git commit -qm "Add batches helper"; git push -q -u origin feat/batches
echo "ready: /workspace/repo on feat/batches"
