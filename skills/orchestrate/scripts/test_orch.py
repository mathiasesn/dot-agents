#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Runs orch.py against throwaway repos, with a stub gh."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# A git hook sets GIT_DIR and GIT_INDEX_FILE: with them, this test changes the real repo.
for k in [k for k in os.environ if k.startswith('GIT_')]:
    del os.environ[k]
ORCH = Path(__file__).with_name('orch.py')
GH = """#!/usr/bin/env python3
import json, os, sys
a = ' '.join(sys.argv[1:])
if a.startswith('api user'): print('me')
elif a.startswith('pr view'): print(os.environ['STUB_PR'])
elif a.startswith('pr list'): print(os.environ.get('STUB_PRS', '[]'))
elif 'rules/branches' in a:
    print(json.dumps([{'type': 'required_status_checks', 'parameters': {'required_status_checks': [{'context': 'ci-global'}]}}]))
else: sys.exit('unexpected gh call: ' + a)
"""
SPEC = """# T

## Goals

- one

```sh
## not a heading
```

## Acceptance criteria

- total(2, 2) is 4

## Risks

- secret risk
"""
WF = """name: ci
on:
  pull_request:
    branches: [main]
    paths: ['app/**', '!app/docs/**']
defaults: {run: {working-directory: app}}
jobs:
  test:
    steps:
      - uses: actions/checkout@v4
      - run: pytest -q
      - run: sudo apt-get update
  lint:
    uses: ./.github/workflows/lint.yml
    with: {dir: app}
"""
LINT = """on:
  workflow_call:
    inputs: {dir: {type: string}, tool: {type: string, default: ruff}}
jobs:
  go:
    steps:
      - run: ${{ inputs.tool }} check
        working-directory: ${{ inputs.dir }}
"""


def sh(cmd, cwd):
    r = subprocess.run(['bash', '-ec', cmd], cwd=cwd, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def orch(cwd, *args, rc=0, **env):
    r = subprocess.run([sys.executable, str(ORCH), *args], cwd=cwd, capture_output=True, text=True, check=False, env={**os.environ, **env})
    assert r.returncode == rc, f'{args}: exit {r.returncode}, not {rc}\n{r.stdout}{r.stderr}'
    return r.stdout + r.stderr


def has(text, *parts):
    for p in parts:
        assert p in text, f'missing {p!r} in:\n{text}'


with tempfile.TemporaryDirectory(prefix='test-orch-') as tmp:
    tmp = Path(tmp)
    (tmp / 'bin').mkdir()
    (tmp / 'bin/gh').write_text(GH)
    (tmp / 'bin/gh').chmod(0o755)
    os.environ |= {'PATH': f"{tmp / 'bin'}:{os.environ['PATH']}", 'HOME': str(tmp), 'CLAUDE_CONFIG_DIR': str(tmp / 'cfg'),
                   'CLAUDE_CODE_SESSION_ID': 'sess', 'GIT_CONFIG_GLOBAL': str(tmp / 'gitconfig')}
    (tmp / 'gitconfig').write_text('[user]\n name = t\n email = t@t\n[init]\n defaultBranch = main\n')
    repo = tmp / 'repo'
    (repo / 'app').mkdir(parents=True)
    (repo / '.github/workflows').mkdir(parents=True)
    (repo / '.github/workflows/ci.yml').write_text(WF)
    (repo / '.github/workflows/lint.yml').write_text(LINT)
    (repo / '.github/workflows/docs.yml').write_text(WF.replace("'app/**', '!app/docs/**'", "'docs/**'").replace('pytest -q', 'mkdocs'))
    (repo / 'app/calc.py').write_text('LIMIT = 10\n\n\ndef total(a, b):\n    return a - b\n')
    (repo / 'app/test_calc.py').write_text('from calc import total\n\nassert total(2, 0) == 2\n')
    (repo / 'app/pyproject.toml').write_text('[project]\nversion = "1.0.0"\n')
    (repo / '.gitignore').write_text('__pycache__/\n')
    (repo / 'specs').mkdir()
    (repo / 'specs/t.md').write_text(SPEC)
    sh(f'git init -q; git add app .github .gitignore; git commit -qm init; git clone -q --bare . {tmp}/o.git; git remote add origin {tmp}/o.git; '
       'git fetch -q; git remote set-head origin main', repo)

    # start: a large session stops before anything is made
    log = tmp / 'cfg/projects/x/sess.jsonl'
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({'type': 'assistant', 'message': {'usage': {'input_tokens': 5, 'cache_read_input_tokens': 150_000}}}) + '\n')
    has(orch(repo, 'start', '--branch', 'feat/x', '--spec', 'specs/t.md', rc=4), 'holds 150k', '/clear')
    assert not (repo / 'feat').exists()
    out = orch(repo, 'start', '--branch', 'feat/x', '--spec', 'specs/t.md', '--keep-session')
    tree = repo / 'feat/x'
    base = sh('git rev-parse HEAD', repo)
    has(out, f'Worktree: {tree}', f'Baseline: {base}', 'Base: origin/main, 0 commits ahead')
    ctx = repo / '.git/review-context/feat-x.md'
    has(ctx.read_text(), '### Acceptance criteria\n\n- total(2, 2) is 4', '## not a heading', str(repo / 'specs/t.md'))
    assert 'secret risk' not in ctx.read_text()
    has(orch(repo, 'start', '--branch', 'feat/x', rc=1), 'already checked out')
    has(orch(repo, 'start', '--here', rc=1), 'needs a feature branch')
    pr = {'number': 7, 'author': {'login': 'other'}, 'headRefName': 'feat/x', 'baseRefName': 'main', 'isCrossRepository': False}
    has(orch(repo, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(pr)), 'not yours')
    has(orch(repo, 'start', '--pr', '7', STUB_PR=json.dumps(pr | {'author': {'login': 'me'}})), f'Worktree: {tree}', 'existed: read it')

    # accept: tests first, then what must be rejected, then the fix
    test = tree / 'app/test_calc.py'
    test.write_text(test.read_text() + 'assert total(2, 2) == 4\n')
    run_test = 'cd app && python3 test_calc.py'
    has(orch(tree, 'accept', '--scope', 'app/test_calc.py', '--run', run_test, '-m', 'x', rc=1), 'REJECTED', 'fails: cd app')
    has(orch(tree, 'accept', '--scope', 'app/test_calc.py', '--red', run_test, '-m', 'test: total adds'), 'Committed', 'as expected (red)')
    calc = tree / 'app/calc.py'
    calc.write_text('LIMIT = 10  # [DEBUG-a1b2]\n\n\ndef total(a, b):\n    return a + b\n')
    test.write_text(test.read_text().replace('assert total(2, 0) == 2\n', ''))
    (tree / 'stray.txt').write_text('x')
    out = orch(tree, 'accept', '--scope', 'app', '--run', run_test, '-m', 'x', rc=1)
    has(out, 'outside the scope: ?? stray.txt', 'leftover: app/calc.py', 'check removed or changed: app/test_calc.py: assert total(2, 0) == 2')
    sh('git show HEAD:app/test_calc.py > app/test_calc.py', tree)
    calc.write_text(calc.read_text().replace('  # [DEBUG-a1b2]', '') + '\n\ndef small(a):\n    return a < LIMIT\n')
    (tree / 'app/new.py').write_text('X = 1\n')
    has(orch(tree, 'accept', '--scope', 'app', '--pending', 'stray.txt', '--run', run_test, '-m', 'fix: add', '-m', 'body'), '+X = 1', 'Committed', 'app/new.py')
    assert sh('git status --porcelain', tree) == '?? stray.txt', sh('git status --porcelain', tree)
    assert sh('git log -1 --format=%b', tree) == 'body'
    has(orch(tree, 'accept', '--scope', 'app', rc=1), 'no changes inside the scope')

    # context: the git sections change, Intent and the others stay
    ctx.write_text(ctx.read_text() + '\n## Range\n\nold\n\n## Callers\n\ncalc.py:1\n')
    add = tmp / 'add.md'
    add.write_text('## Intent\n\nplan: one step\n\n## Sibling files\n\nnone\n')
    has(orch(tree, 'context', base, '--add', str(add)), 'Still missing: Wrapping control flow, Dependency source.')
    has(ctx.read_text(), 'total(2, 2) is 4', 'plan: one step', '## Sibling files\n\nnone', 'fix: add', f'git diff {base}..', '## Callers\n\ncalc.py:1')
    assert '\nold\n' not in ctx.read_text()

    # mutate: a tested line is killed, an untested one survives, a wrong old text is an error
    muts = tmp / 'm.json'
    muts.write_text(json.dumps([{'file': 'app/calc.py', 'old': 'a + b', 'new': 'a * b + 1'}, {'file': 'app/calc.py', 'old': 'a < LIMIT', 'new': 'a <= LIMIT'},
                                {'file': 'app/calc.py', 'old': 'def ', 'new': ''}]))
    out = orch(tree, 'mutate', str(muts), '--cwd', 'app', '--run', 'python3 test_calc.py', rc=1)
    has(out, 'unmodified: passes', "KILLED   app/calc.py: 'a + b'", "SURVIVED app/calc.py: 'a < LIMIT'", 'occurs 2 times', '1 of 3 killed')
    has(orch(tree, 'mutate', str(muts), '--run', 'false', rc=1), 'proves nothing')
    has(calc.read_text(), 'a + b')

    has(orch(repo, 'finish', base, rc=1), 'already merged')

    # finish: a conflict with the base, a version the base already has, an overlapping PR, the CI commands
    toml = tree / 'app/pyproject.toml'
    toml.write_text(toml.read_text().replace('1.0.0', '1.0.1'))
    sh('rm stray.txt; git commit -qam bump', tree)
    out = orch(tree, 'finish', base)
    has(out, '[ci.yml / test] in app: pytest -q', '[ci.yml / go] in app: ruff check', 'not shown: 1 steps', 'Open PRs on the same files: none', 'Required checks on main: ci-global', 't: fix: add')
    assert 'mkdocs' not in out and 'FIX:' not in out, out
    sh('''git switch -qc other; sed -i s/1.0.0/1.0.1/ app/pyproject.toml; sed -i 's/a - b/b - a/' app/calc.py; git commit -qam other
          git push -q origin other:main other:refs/pull/9/head; git switch -q main''', repo)
    prs = json.dumps([{'number': 9, 'title': 'Other', 'headRefName': 'other', 'files': [{'path': 'app/calc.py'}]},
                      {'number': 10, 'title': 'Self', 'headRefName': 'feat/x', 'files': [{'path': 'app/calc.py'}]}])
    (tree / 'left.log').write_text('x')
    out = orch(tree, 'finish', base, rc=1, STUB_PRS=prs)
    has(out, 'conflicts with the base: app/calc.py', 'version 1.0.1 is already on the base', '#9 Other | app/calc.py | CONFLICTS in app/calc.py', 'uncommitted: ?? left.log')
    assert '#10' not in out
print('ok')
