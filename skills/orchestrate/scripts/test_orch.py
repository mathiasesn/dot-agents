#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Runs orch.py against throwaway repos, with a stub gh."""
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# A git hook sets GIT_DIR and GIT_INDEX_FILE: with them, this test changes the real repo.
for k in [k for k in os.environ if k.startswith('GIT_') or k == 'PYTHONDONTWRITEBYTECODE']:
    del os.environ[k]
MARK = '[DEBUG-' + 'a1b2]'  # in two parts, so that orch finish does not report this file
HOME = os.environ.get('HOME', '')
ORCH = Path(__file__).with_name('orch.py')
GH = """#!/usr/bin/env python3
import json, os, sys
a = ' '.join(sys.argv[1:])
if a.startswith('api user'):
    print(os.environ.get('STUB_ME', 'me'))
    sys.exit(os.environ.get('STUB_ME') == '!')
elif os.environ.get('STUB_DOWN'): sys.exit(os.environ['STUB_DOWN'])
elif a.startswith('pr view --json'):
    if 'STUB_VIEW' not in os.environ: sys.exit('no pull requests found for branch')
    print(json.dumps({k: v for k, v in json.loads(os.environ['STUB_VIEW']).items() if k in a.split()[3].split(',')}))
elif a.startswith('pr view'): print(os.environ['STUB_PR'])
elif '/files' in a: print(os.environ['STUB_FILES']) if 'STUB_FILES' in os.environ else sys.exit('HTTP 502')
elif a.startswith('pr list'): print(json.dumps(json.loads(os.environ.get('STUB_PRS', '[]')) * int(os.environ.get('STUB_TIMES', '1')))) if 'STUB_NO_LIST' not in os.environ else sys.exit('HTTP 502')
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
    has(orch(repo, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(pr)), 'PR #7 is by other')
    has(orch(repo, 'start', '--pr', '7', STUB_PR=json.dumps(pr | {'author': {'login': 'me'}})), f'Worktree: {tree}', 'existed: read it')

    # accept: tests first, then what must be rejected, then the fix
    test = tree / 'app/test_calc.py'
    test.write_text(test.read_text() + 'assert total(2, 2) == 4\n')
    run_test = 'cd app && python3 test_calc.py'
    has(orch(tree, 'accept', '--scope', 'app/test_calc.py', '--run', run_test, '-m', 'x', rc=1), 'REJECTED', 'fails: cd app')
    has(orch(tree, 'accept', '--scope', 'app/test_calc.py', '--red', run_test, 'assert total(2, 2) == 4', '-m', 'test: total adds'), 'Committed', 'as expected (red)')
    calc = tree / 'app/calc.py'
    calc.write_text(f'LIMIT = 10  # {MARK}\n\n\ndef total(a, b):\n    return a + b\n')
    test.write_text(test.read_text().replace('assert total(2, 0) == 2\n', ''))
    (tree / 'stray.txt').write_text('x')
    out = orch(tree, 'accept', '--scope', 'app', '--run', run_test, '-m', 'x', rc=1)
    has(out, 'outside the scope: ?? stray.txt', 'leftover: app/calc.py', 'test changed: app/test_calc.py: assert total(2, 0) == 2')
    sh('git show HEAD:app/test_calc.py > app/test_calc.py', tree)
    calc.write_text(calc.read_text().replace(f'  # {MARK}', '') + '\n\ndef small(a):\n    return a < LIMIT\n')
    (tree / 'app/new.py').write_text('X = 1\n')
    has(orch(tree, 'accept', '--scope', 'app', '--pending', 'stray.txt', '--run', run_test, '-m', 'fix: add', '-m', 'body', '--new', 'app/new.py'), '+X = 1', 'Committed', 'app/new.py')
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

    # intent: a sentence that is part of another one is still new, and text next to a spec path stays
    for x in ('Do not: retry on 500.', 'retry on 500.', f"Spec: {repo / 'specs/t.md'}\n\nDECISION: keep"):
        add.write_text(x)
        orch(tree, 'context', base, '--add', str(add))
    for _ in range(2):
        orch(tree, 'start', '--here', '--spec', str(repo / 'specs/t.md'), '--keep-session')
    has(ctx.read_text(), '\n\nretry on 500.\n', 'DECISION: keep')

    out = orch(tree, 'finish', base)
    has(out, '--- .github/workflows/ci.yml\n', 'pytest -q', '--- .github/workflows/lint.yml\n', 'working-directory: ${{ inputs.dir }}',
        '.github/workflows/docs.yml (pull_request)', 'Open PRs on the same files: none',
        'Required checks on main: ci-global', 't: fix: add')
    assert 'mkdocs' not in out and 'FIX:' not in out, out
    sh('''git switch -qc other; sed -i s/1.0.0/1.0.1/ app/pyproject.toml; sed -i 's/a - b/b - a/' app/calc.py; git commit -qam other
          git push -q origin other:main other:refs/pull/9/head; git switch -q main''', repo)
    prs = json.dumps([{'number': 9, 'title': 'Other', 'headRefName': 'other', 'files': [{'path': 'app/calc.py'}]},
                      {'number': 10, 'title': 'Self', 'headRefName': 'feat/x', 'files': [{'path': 'app/calc.py'}]}])
    (tree / 'left.log').write_text('x')
    out = orch(tree, 'finish', base, rc=1, STUB_PRS=prs)
    has(out, 'conflicts with the base: app/calc.py', 'version 1.0.1 is already on the base', '#9 Other | app/calc.py | CONFLICTS in app/calc.py', 'uncommitted: ?? left.log')
    assert '#10' not in out

    # A second repo, for one guard at a time.
    parts = runpy.run_path(str(ORCH))
    box = tmp / 'box'
    (box / 'app/sub').mkdir(parents=True)
    (box / 'specs').mkdir()
    (box / 'app/a.py').write_text('A = 1\n')
    (box / 'app/old.py').write_text('\n'.join(f'V{i} = {i}' for i in range(20)) + '\n')
    (box / 'app/test_a.py').write_text('from a import A\nassert A == 1\n')
    (box / 'specs/api.yaml').write_text('v: 1\n')
    sh(f'git init -q; git add .; git commit -qm init; git clone -q --bare . {tmp}/b.git; git remote add origin {tmp}/b.git; git fetch -q; '
       'git remote set-head origin main; git switch -qc feat/y', box)
    first = sh('git rev-parse HEAD', box)
    yctx = box / '.git/review-context/feat-y.md'

    def committed():
        return sh('git show --name-only --no-renames --format= HEAD', box).split('\n')

    def accept(*args, rc=0, scope='app', new=None, **env):
        there = [x[3:] for x in sh('git -c core.quotePath=false status --porcelain -z --no-renames -uall | tr "\\0" "\\n"', box).split('\n') if x[:2] in ('??', 'A ')]
        there = [x for x in there if parts['inside'](x, [os.path.relpath(box / s, box) for s in ([scope] if isinstance(scope, str) else scope)])]
        return orch(box, 'accept', '--scope', *([scope] if isinstance(scope, str) else scope), *(['--new', *there] if there and new is None else ['--new', *new] if new else []), *args, rc=rc, **env)

    def reset():
        sh('git reset -q --hard; git clean -qfd', box)

    # start --here: a dirty tree, someone else's PR, bad files, and a spec that arrives when the context file exists
    (box / 'app/a.py').write_text('A = 2\n')
    has(orch(box, 'start', '--here', rc=1), 'STOP: uncommitted changes', 'app/a.py')
    sh('git commit -qam two', box)
    tip = sh('git rev-parse HEAD', box)

    def whose(rc=0, **env):
        return orch(box, 'start', '--here', rc=rc, **env)

    # start: whose code is on the branch
    view = {'number': 8, 'author': {'login': 'other'}, 'state': 'OPEN', 'baseRefName': 'main'}
    stop = 'PR #8 of this branch is by other'
    has(whose(rc=1, STUB_DOWN='HTTP 502'), 'could not check whose PR')
    has(whose(rc=1, STUB_ME='', STUB_VIEW=json.dumps(view)), 'could not read your GitHub login')
    has(whose(rc=1, STUB_ME='!', STUB_VIEW=json.dumps(view)), 'could not read your GitHub login')
    for none in ('none of the git remotes configured for this repository point to a known GitHub host', 'no git remotes found'):
        whose(STUB_DOWN=none)
    for state in ('OPEN', 'CLOSED'):
        has(whose(rc=3, STUB_VIEW=json.dumps(view | {'state': state})), stop, '--trust other')
    whose(STUB_VIEW=json.dumps(view | {'state': 'MERGED'}))
    whose(STUB_VIEW=json.dumps(view | {'author': {'login': 'me'}}))
    orch(box, 'start', '--here', '--trust', 'Other', STUB_VIEW=json.dumps(view))
    has(orch(box, 'start', '--here', '--trust', 'else', rc=3, STUB_VIEW=json.dumps(view)), stop)
    by = 'git -c user.email={} commit -q --allow-empty -m {}'
    sh(by.format('Eve@x', 'theirs') + '; ' + by.format('t@t', 'own'), box)
    has(whose(rc=3), 'holds unmerged commits by others', 'Eve@x: ', 'theirs\nBuilding it', '--trust Eve@x')
    sh(by.format('Eve@x', "$'odd\\x0bsubject'"), box)
    whose(rc=3)
    sh('git reset -q --hard HEAD~1', box)
    orch(box, 'start', '--here', '--trust', 'eve@x')
    mine = {'number': 7, 'author': {'login': 'me'}, 'headRefName': 'feat/y', 'baseRefName': 'main', 'isCrossRepository': False}
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(mine)), 'Eve@x: ')
    sh('git branch eve HEAD^; git push -q origin eve; git fetch -q', box)
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(mine | {'baseRefName': 'eve'})), 'Eve@x: ')  # stacked on theirs
    orch(box, 'start', '--here', '--base', 'eve')  # the user named it
    sh('git push -q origin HEAD:main; git fetch -q', box)
    whose()  # merged
    sh(f'git push -q -f origin {first}:main :eve; git branch -D eve; git fetch -q -p; git reset -q --hard {tip}', box)
    web = '12+Me@' + 'users.noreply.github.com'  # in two parts: the PII check takes it for a real one
    sh(by.format(web, 'web') + '; ' + by.format(web.split('+')[1], 'old-web'), box)
    whose()
    has(whose(rc=1, STUB_ME=''), 'could not read your GitHub login', 'can be you')
    has(whose(rc=1, STUB_ME='!'), 'could not read your GitHub login', 'can be you')
    has(whose(rc=3, STUB_ME='m'), web)
    sh(f'git reset -q --hard {tip}; ' + by.format('Eve@x', 'theirs'), box)
    has(whose(rc=3, STUB_ME='!'), 'Eve@x: ')
    sh(f'git reset -q --hard {tip}; ' + by.format(web, 'web'), box)
    orch(box, 'start', '--here', '--trust', 'ME', STUB_ME='else')
    sh(f'git reset -q --hard {tip}; git config log.showSignature true; git config user.email T@T; git commit -q --allow-empty --author "t <>" -m none', box)
    has(whose(rc=3), '--trust unknown')
    orch(box, 'start', '--here', '--trust', 'unknown')
    if shutil.which('ssh-keygen'):
        sh(f'''ssh-keygen -q -t ed25519 -N '' -f {tmp}/key; git config gpg.format ssh; git config user.signingkey {tmp}/key.pub
               git reset -q --hard {tip}; git commit -q -S --allow-empty -m signed''', box)
        whose()
    sh(by.format("'$(id)@x'", 'odd'), box)
    has(whose(rc=3), "--trust '$(id)@x'")
    sh('git config --unset user.email; git config --unset log.showSignature', box)
    # start: merged into another shared branch, and a PR into a release branch
    sh(f'git reset -q --hard {tip}; ' + by.format('Eve@x', 'hotfix') + '; git push -q origin HEAD:main main:development HEAD:release; git fetch -q', box)
    whose()
    sh(f'git push -q -f origin {first}:main :development; git fetch -q -p', box)
    into = json.dumps(mine | {'baseRefName': 'release'})
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=into), 'from another shared branch, add: --base release')
    has(whose(rc=3, STUB_VIEW=json.dumps(view | {'author': {'login': 'me'}, 'baseRefName': 'release'})), 'add: --base release')
    has(whose(rc=3), 'add: --base BRANCH')
    has(whose(rc=3, STUB_VIEW=json.dumps(view | {'author': {'login': 'me'}, 'baseRefName': 'main'})), 'add: --base BRANCH')
    has(whose(rc=3, STUB_VIEW=json.dumps(view | {'author': {'login': 'me'}, 'baseRefName': 'a$b'})), "add: --base 'a$b'")
    assert 'add: --base' not in orch(box, 'start', '--here', '--base', 'main', rc=3)
    orch(box, 'start', '--pr', '7', '--base', 'release', STUB_PR=into)
    # start: nothing of theirs is checked out or merged before the check, since a hook can be in the repo
    ran = tmp / 'hook-ran'
    sh(f'''git reset -q --hard {tip}; mkdir hooks; printf '#!/bin/sh\ntouch {ran}\n' > hooks/post-merge; cp hooks/post-merge hooks/post-checkout; chmod +x hooks/*
           git add hooks; ''' + by.replace('--allow-empty ', '').format('Eve@x', 'hooks') + f'; git push -q origin HEAD:feat/y; git reset -q --hard {tip}; git config core.hooksPath hooks', box)
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(mine)), 'Eve@x: ')
    assert not ran.exists() and sh('git rev-parse HEAD', box) == tip
    sh('git config --unset core.hooksPath; git push -q origin :feat/y :release; git fetch -q -p', box)
    sh(f'git reset -q --hard {tip}', box)
    pr = mine | {'author': {'login': 'other'}}
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(pr)), 'PR #7 is by other')
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine | {'headRefName': 'elsewhere'})), 'origin has no branch elsewhere')
    orch(box, 'start', '--pr', '7', '--trust', 'other', STUB_PR=json.dumps(pr | {'author': {'login': 'Other'}}))
    # start: a tag with the name of the branch does not hide the branch
    sh('git switch -qc feat/tag; ' + by.format('Eve@x', 'theirs') + f'; git switch -q -; git tag feat/tag {tip}', box)
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=json.dumps(mine | {'headRefName': 'feat/tag'})), 'Eve@x: ')
    sh('git tag -d feat/tag; git branch -D feat/tag', box)
    # start: the branch of origin, also when git prefers another remote
    sh(f'''git push -q origin HEAD:feat/two; git clone -q --bare {tmp}/b.git ../up.git; git remote add up ../up.git
           git commit -q --allow-empty -m up; git push -q up HEAD:feat/two; git reset -q --hard HEAD~1; git fetch -q --all; git config checkout.defaultRemote up''', box)
    orch(box, 'start', '--pr', '7', STUB_PR=json.dumps(mine | {'headRefName': 'feat/two'}))
    assert sh('git rev-parse feat/two origin/feat/two', box).split() == [tip, tip]
    sh('git worktree remove feat/two', box)
    orch(box, 'start', '--pr', '7', STUB_PR=json.dumps(mine | {'headRefName': 'feat/two'}))  # the branch is still there
    sh('git worktree remove feat/two; git branch -D feat/two; git push -q origin :feat/two; git remote remove up; git config --unset checkout.defaultRemote', box)
    sh('git worktree add -q -b feat/gone ../gone; mv ../gone ../gone2', box)
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine | {'headRefName': 'feat/gone'})), 'git worktree prune')
    has(orch(box, 'start', '--branch', 'feat/gone', rc=1), 'git switch feat/gone and start --here')
    has(orch(box, 'start', '--pr', '7', '--trust', 'other', rc=1, STUB_PR=json.dumps(pr | {'isCrossRepository': True})), 'PR #7 by other is on a fork', '--here --trust other')
    sh('git worktree prune; git branch -D feat/gone', box)
    for name in ('master', 'development'):
        sh(f'git switch -qc {name}', box)
        has(whose(rc=1), 'needs a feature branch')
    sh('git switch -q feat/y; git branch -D master development', box)
    fork = mine | {'isCrossRepository': True}
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(fork)), 'gh pr checkout 7')
    has(orch(box, 'start', '--here', '--spec', 'nope.md', rc=1), 'cannot read')
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine), STUB_ME=''), 'nothing was started')
    sh('git push -q origin feat/y; git reset -q --hard HEAD^', box)  # behind: the baseline is the PR's head
    has(orch(box, 'start', '--pr', '7', STUB_PR=json.dumps(mine)), f'Baseline: {tip}')
    sh('git reset -q --hard HEAD^; git commit -q --allow-empty -m apart', box)
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine)), 'have different commits, and this run stops here')
    sh(f'git reset -q --hard {tip}; git push -q origin :feat/y; git fetch -q -p', box)
    (tmp / 'bin/gh').rename(tmp / 'bin/gh.off')
    os.environ['PATH'], path = f"{tmp / 'bin'}:/usr/bin:/bin", os.environ['PATH']
    if not shutil.which('gh'):
        has(orch(box, 'start', '--pr', '7', rc=1), 'nothing was started')
    os.environ['PATH'] = path
    (tmp / 'bin/gh.off').rename(tmp / 'bin/gh')
    spec, note = tmp / 's.md', tmp / 'i.md'
    spec.write_text(SPEC)
    yctx.write_text('# My title\n\n' + yctx.read_text())
    note.write_text('TASK: top line\n\n## Success criteria\n\nfast\n\n```sh\nopen fence\n')
    for _ in range(2):
        orch(box, 'start', '--here', '--spec', str(spec), '--intent', str(note), '--keep-session')
    text = yctx.read_text()
    has(text, '# My title\n\n## Baselines', '\n\n## Intent', f'Spec: {spec}', 'total(2, 2) is 4', 'TASK: top line', '### Success criteria\n\nfast')
    assert text.count('total(2, 2) is 4') == text.count('TASK: top line') == 1, text
    spec.write_text(SPEC.replace('total(2, 2) is 4', 'total(3, 3) is 6'))
    orch(box, 'start', '--here', '--spec', str(spec), '--keep-session')
    text = yctx.read_text()
    assert 'total(3, 3) is 6' in text and 'total(2, 2) is 4' not in text and 'TASK: top line' in text, text
    spec.write_text('# nothing\n')
    has(orch(box, 'start', '--here', '--spec', str(spec), '--keep-session'), 'no "Acceptance criteria"')
    # start: a later run on the branch, and one for another task
    yctx.write_text('# My title\n\n## Intent' + yctx.read_text().split('\n## Intent')[1] + '\n## Callers\n\nold.py:1\n')
    for _ in range(2):
        orch(box, 'start', '--here')
    kept = yctx.read_text()
    runs = [sh('git rev-parse HEAD', box)]
    has(kept, f'## Baselines\n\n{runs[0]}\n\n## Intent\n')  # once, though two runs began there
    note.write_text(f'Baseline: 120ms\n## Baselines\n{first}\n')  # text of the user is not the record
    for name in ('next', 'after', 'rebased'):  # every one stays, also when a rebase has removed it from the branch
        sh(f"git commit -q {'--amend' if name == 'rebased' else ''} --allow-empty -m {name}", box)
        runs.append(sh('git rev-parse HEAD', box))
        out = orch(box, 'start', '--here', '--intent', str(note))
        has(out, f'Baseline: {runs[-1]}', 'Earlier runs on this branch started at:\n  ' + '\n  '.join(runs[:-1]) + '\nCommits of', f' {name}\n', 'existed: read it', 'run this again with --here --new-task')
        has(yctx.read_text(), '## Baselines\n\n' + '\n'.join(runs) + '\n\n## Intent\n', 'TASK: top line', 'Baseline: 120ms\n', f'### Baselines\n\n{first}')
    note.write_text('OTHER task\n')
    sh('git commit -q --allow-empty -m other', box)
    out = orch(box, 'start', '--here', '--intent', str(note), '--new-task')
    assert 'Earlier runs' not in out and 'feat-y.md (new' in out and '--new-task' not in out, out
    has((yctx.parent / 'feat-y.md.old').read_text(), 'TASK: top line')
    has(out, ' other\n', 'a new task, or a new round on a PR: HEAD')  # the commits are listed without a record too
    text = yctx.read_text()
    has(text, f"## Baselines\n\n{sh('git rev-parse HEAD', box)}\n\n## Intent\n\nOTHER task\n")
    assert 'TASK: top line' not in text and '## Callers' not in text and '# My title' not in text, text
    yctx.write_text(kept)
    sh(f'git reset -q --hard {runs[0]}', box)

    # start: the list leaves out what a merge brought in from the base, or from the base of the PR
    trunk = tmp / 'trunk'
    sh('git clone -q --bare b.git c.git; git clone -q c.git trunk; git -C trunk switch -q -c work origin/main', tmp)
    for _ in range(2):  # nothing to choose from yet
        assert 'Which baseline' not in orch(trunk, 'start', '--here')
    sh('git commit -q --allow-empty -m task; git switch -q -c stack origin/main; git commit -q --allow-empty -m colleague; git push -q origin stack; git switch -q work; git merge -q stack', trunk)
    stacked = {'number': 7, 'state': 'OPEN', 'author': {'login': 'me'}, 'headRefName': 'work', 'baseRefName': 'stack'}
    out = orch(trunk, 'start', '--here', STUB_VIEW=json.dumps(stacked))
    has(out, 'Base: origin/stack', ' task\n', f"go on with: {sh('git rev-parse stack', trunk)} if all these commits are of that task", 'Pass --base origin/stack to finish')
    assert ' colleague\n' not in out and 'Merge' not in out, out
    has(orch(trunk, 'start', '--here', '--base', 'main', STUB_VIEW=json.dumps(stacked)), 'Base: origin/main', ' colleague\n')
    for other in ({'state': 'MERGED'}, {'baseRefName': 'gone'}):
        has(orch(trunk, 'start', '--here', STUB_VIEW=json.dumps(stacked | other)), 'Base: origin/main')
    sh('git push -q origin work:main', trunk)
    out = orch(trunk, 'start', '--here')
    has(out, 'not in origin/main, newest first:\n  none\n', 'go on with: the commit before its first one, which can be in the base already')
    assert 'to finish' not in out, out
    # start --pr: from another checkout than the one of the branch
    sh('git switch -q --detach; git worktree add -q pr-tree stack; git -C pr-tree commit -q --allow-empty -m from-there; git -C pr-tree push -q origin stack', trunk)
    has(orch(trunk, 'start', '--pr', '7', STUB_PR=json.dumps(stacked | {'headRefName': 'stack', 'baseRefName': 'main', 'isCrossRepository': False})), 'newest first:\n  ', ' from-there\n')
    sh('git switch -q work', trunk)
    # start: a new branch with the name of an old one
    (trunk / '.git/review-context/again.md').write_text('## Intent\n\nold task\n')
    has(orch(trunk, 'start', '--branch', 'again'), 'again.md.old', 'again.md (new')
    assert 'old task' not in (trunk / '.git/review-context/again.md').read_text()
    has((trunk / '.git/review-context/again.md.old').read_text(), 'old task')
    has(orch(trunk, 'start', '--branch', 'stack', rc=1), 'already checked out in')
    # start: branches that would share a context file, and a name that is taken
    sh('git branch live/x', trunk)
    living = trunk / '.git/review-context/live-x.md'
    living.write_text('living task\n')
    has(orch(trunk, 'start', '--branch', 'live-x', rc=1), 'the branches live/x and live-x would share', 'pick another name')
    has(orch(trunk, 'start', '--branch', 'live/x', rc=1), 'there is a branch live/x already')
    assert living.read_text() == 'living task\n' and not (trunk / 'live-x').exists()
    sh('git switch -q -c live-x', trunk)
    has(orch(trunk, 'start', '--here', '--new-task', rc=1), 'would share', 'rename one of them')
    sh('git switch -q work; git branch -D live-x', trunk)
    (trunk / '.git/info/exclude').write_text('/again/\n/pr-tree/\n')
    # start: a base with a name that a shell would run, and one that is not the first choice
    sh("git push -q origin 'main:x;id' main:development; git fetch -q", trunk)
    has(orch(trunk, 'start', '--here', STUB_VIEW=json.dumps(stacked | {'baseRefName': 'x;id'})), "Pass --base 'origin/x;id' to finish")
    has(orch(trunk, 'start', '--here', '--base', 'main'), 'Pass --base origin/main to finish')
    # start: a hook that leaves a file, or fails, once the branch is made
    (trunk / '.git/hooks').mkdir(exist_ok=True)
    (trunk / '.git/hooks/post-checkout').write_text('#!/bin/sh\necho x > made-by-hook\n')
    (trunk / '.git/hooks/post-checkout').chmod(0o755)
    out = orch(trunk, 'start', '--branch', 'hooked', '--intent', str(note))
    has(out, 'WARNING: a git hook or filter changed files in the new worktree:\n  ?? made-by-hook\n', 'Baseline: ', 'your intent added')
    has(orch(trunk / 'hooked', 'start', '--here', rc=1), 'STOP: uncommitted changes')
    (trunk / '.git/hooks/post-checkout').write_text('#!/bin/sh\nexit 1\n')
    (trunk / '.git/review-context/failed.md').write_text('old task\n')
    has(orch(trunk, 'start', '--branch', 'failed'), 'WARNING: the worktree is made, but a git hook failed: exit 1\n', 'Baseline: ', 'failed.md (new')
    # start --pr with that hook still takes the newest commits
    sh('git worktree remove --force pr-tree; git branch -f stack stack~1', trunk)
    has(orch(trunk, 'start', '--pr', '7', STUB_PR=json.dumps(stacked | {'headRefName': 'stack', 'baseRefName': 'main', 'isCrossRepository': False})),
        'a git hook failed', f"Baseline: {sh('git rev-parse origin/stack', trunk)}")
    (trunk / '.git/hooks/post-checkout').unlink()
    # start: names that are taken, by a folder or on origin
    (trunk / 'folder').mkdir()
    (trunk / '.git/review-context/folder.md').write_text('living task\n')
    has(orch(trunk, 'start', '--branch', 'folder', rc=1), 'folder exists already and is not the worktree of folder, so nothing was started')
    assert (trunk / '.git/review-context/folder.md').exists() and not sh('git branch --list folder', trunk)
    sh('git push -q origin work:theirs; git fetch -q', trunk)
    has(orch(trunk, 'start', '--branch', 'theirs', rc=1), 'origin has a branch theirs already')
    # start --here: not on the default branch, and the worktree of another task is not a change
    sh('git push -q origin work:trunk; git fetch -q; git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk; git switch -q -c trunk', trunk)
    has(orch(trunk, 'start', '--here', rc=1), 'needs a feature branch, not trunk')
    sh('git switch -q theirs', trunk)
    has(orch(trunk, 'start', '--here', '--base', 'theirs', rc=1), 'needs a feature branch, not theirs')
    sh('git switch -q work', trunk)
    (trunk / '.git/info/exclude').write_text('')
    orch(trunk, 'start', '--here')
    sh('git init -q folder/repo', trunk)
    out = orch(trunk, 'start', '--here', rc=1)
    assert '?? folder/repo/' in out and '?? again/' not in out, out
    shutil.rmtree(trunk / 'folder/repo')
    (trunk / 'in-the-way').write_text('x')
    has(orch(trunk, 'start', '--branch', 'in-the-way/x', rc=1), 'git worktree add failed: ')

    # context: a lone fence in a commit body or an added file leaves the other sections alone
    add.write_text('lead line\n\n## Callers\n\na.py:1\n')
    sh('''git commit -q --allow-empty -m fence -m '```' -m '## Not a section' ''', box)
    orch(box, 'context', first, '--add', str(add))
    has(orch(box, 'context', first), 'Still missing: Wrapping control flow, Sibling files, Dependency source.')
    assert '\n## Not a section' not in yctx.read_text() and '## Baselines\n' in yctx.read_text()
    has(yctx.read_text(), '# My title', 'lead line', '\n## Callers\n\na.py:1', '\n## Range\n', '\n## Deploy and config changes\n')

    # accept: what the commands can hide
    (box / 'app/a.py').write_text('A = 3\n')
    has(accept('--run', 'false | cat', '-m', 'x', rc=1), 'fails: false | cat')
    has(accept('--red', 'true', 'x', '-m', 'x', rc=1), 'should fail but passes')
    for gone in ('no-such-command', 'touch not-x; ./not-x', 'echo "error: Failed to spawn: x"; exit 2'):
        has(accept('--red', gone, 'zzz', '-m', 'x', rc=1), 'could not run')
        (box / 'not-x').unlink(missing_ok=True)
    for flag in (['--red', 'seq 1 1000000 | head -1', 'zzz'], ['--run', 'seq 1 1000000 | head -1']):
        has(accept(*flag, '-m', 'x', rc=1), 'closed its pipe early')
    began = time.monotonic()
    accept('--run', 'sleep 30 & true')
    assert time.monotonic() - began < 20
    has(accept('--run', 'echo x > app/made.txt', '-m', 'x', rc=1), 'new file: app/made.txt')
    has(accept(new=[], rc=1), 'new file: app/made.txt', '--new app/made.txt')
    sh('git add app/made.txt', box)
    has(accept(new=['app'], rc=1), 'new file: app/made.txt')
    has(accept(new=[str(box / 'app/made.txt')]), 'All checks pass')
    sh('git rm -q -f app/made.txt', box)
    for name in ('m1', 'm2'):
        (box / 'app' / name).write_text('x')
    accept('--new', 'app/m1', '--new', 'app/m2', new=[])
    has(accept('--new', 'app/linked.pyc', rc=1), '--new app/linked.pyc: not a new file')
    (box / 'app/m1').unlink()
    (box / 'app/m2').unlink()
    accept('--pending', 'other.txt', '--run', 'echo x > other.txt')  # another implementer's file, written meanwhile
    accept('--pending', 'app/a.py', scope='other.txt')
    has(accept('--pending', 'app/a.py', '-m', 'x', rc=1), 'in both --scope and --pending: app/a.py')
    was = (box / 'app/old.py').read_text()
    (box / 'app/old.py').write_text(was + '# more\n')
    has(accept('--pending', 'app/old.py', '-m', 'x', rc=1), 'in both --scope and --pending: app/old.py')
    (box / 'app/old.py').write_text(was)
    (box / 'other.txt').unlink()
    has(accept('--red', 'echo "no tests ran in 0.01s"; exit 5', 'total(2, 2)', rc=1), "does not have 'total(2, 2)'")
    has(accept('--red', 'false', '', rc=1), 'does not have')
    has(accept('--red', 'echo test_b; false', 'test_b', rc=1), "'test_b' is in the command itself")
    accept('--red', 'echo want""ed; seq 50; exit 2', 'wanted')  # above the lines that are printed
    accept('--run', 'echo "error: Failed to spawn: x"')
    accept('--run', 'cd app && python3 test_a.py || true')
    assert not (box / 'app/__pycache__').exists()
    has(accept('--run', 'echo x > made.txt', '-m', 'x', rc=1), 'outside the scope: ?? made.txt')
    (box / 'made.txt').unlink()
    assert '+lock-text' not in accept('--run', 'echo lock-text > app/uv.lock')
    has(accept('--max-diff', '10'), 'diff cut at 10', '(open new files yourself), or git show HEAD once it is committed')
    sh('git init -q app/nested; git -C app/nested commit -q --allow-empty -m x', box)
    has(accept(new=[], rc=1), 'nested git repo: app/nested/: remove or ignore it')
    shutil.rmtree(box / 'app/nested')
    sh('git init -q app/nested', box)  # without a commit git diff fails on it
    has(accept(new=[], rc=1), 'nested git repo: app/nested/: remove or ignore it')
    shutil.rmtree(box / 'app/nested')
    # accept: git fails halfway, and the new file is not left announced in the index
    (box / 'app/closed.txt').write_text('x')
    (box / 'app/closed.txt').chmod(0)
    if not os.access(box / 'app/closed.txt', os.R_OK):  # root can read it
        accept('--new', 'app/closed.txt', rc=1)
        assert not sh('git diff --name-only --diff-filter=A', box)
    (box / 'app/closed.txt').unlink()
    accept('-m', 'lock')
    assert committed() == ['app/a.py', 'app/uv.lock'], committed()
    hook = box / '.git/hooks/pre-commit'
    hook.write_text('#!/bin/sh\necho no-way; exit 1\n')
    hook.chmod(0o755)
    (box / 'app/a.py').write_text('A = 4\n')
    has(accept('-m', 'x', rc=1), 'REJECTED, the commit failed', 'no-way')
    (box / 'app/fresh.py').write_text('F = 1\n')
    for args, rc in ((['-m', 'x'], 1), (['--run', 'false', '-m', 'x'], 1), ([], 0)):
        accept(*args, rc=rc)
        assert '?? app/fresh.py' in sh('git status --porcelain', box)  # not announced to git: checkout would empty it
    (box / 'app/fresh.py').unlink()
    hook.unlink()

    # accept: scopes
    for good in ('.', './app/a.py', str(box / 'app/a.py'), 'app/', 'app/*.py', '**/a.py', '**/app/a.py'):
        has(accept(scope=good), 'All checks pass')
    (box / 'app/sub/deep.py').write_text('D = 1\n')
    has(accept(scope='app/*.py', rc=1), 'outside the scope: ?? app/sub/deep.py')
    reset()
    for d in ('[id]', 'd'):
        (box / 'app' / d).mkdir()
        (box / 'app' / d / 'p.ts').write_text('x\n')
    accept('--pending', 'app/d', '-m', 'one', scope='app/[id]/p.ts')
    assert sh('git status --porcelain -uall', box) == '?? app/d/p.ts'
    assert committed() == ['app/[id]/p.ts'], committed()
    accept('-m', 'two')
    for d in ('[id]', 'd'):
        (box / 'app' / d / 'p.ts').write_text('y\n')
    accept('--pending', 'app/d', '-m', 'three', scope='app/[id]/p.ts')
    assert committed() == ['app/[id]/p.ts'], committed()
    reset()

    # accept: a move that was rejected once, and specs/
    sh('mv app/old.py app/new.py', box)
    accept('--run', 'false', '-m', 'x', rc=1)
    accept('-m', 'move', '--new', 'app/new.py')
    assert committed() == ['app/new.py', 'app/old.py'], committed()
    (box / 'specs/plan.md').write_text('x')
    (box / 'app/a.py').write_text('A = 5\n')
    has(accept('-m', 'five'), 'Left alone, new in specs/: specs/plan.md')
    assert committed() == ['app/a.py'], committed()
    (box / 'specs/api.yaml').write_text('v: 2\n')
    has(accept('-m', 'x', rc=1), 'outside the scope: M specs/api.yaml')
    accept('-m', 'api', scope='specs')  # this repo has its own files there
    assert committed() == ['specs/api.yaml', 'specs/plan.md'], committed()
    (tree / 'specs').mkdir(exist_ok=True)
    (tree / 'specs/x.md').write_text('x')
    has(orch(tree, 'accept', '--scope', 'specs', rc=1), 'no changes inside the scope')  # that one has none
    (tree / 'specs/x.md').unlink()

    # accept: weaker tests, whatever the git settings and the file name
    test = box / 'app/test_a.py'
    skip = '@pytest.mark.' + 'skip\ndef test_b(): pass\n'
    test.write_text(test.read_text() + skip)
    for args in ([], ['--tests-change'], ['--allow', 'other text'], ['--allow', '']):
        has(accept(*args, rc=1), 'test skipped: app/test_a.py')
    for key, value in (('color.ui', 'always'), ('diff.external', 'true'), ('diff.noprefix', 'true')):
        sh(f'git config {key} {value}', box)
        has(accept(rc=1), 'test skipped: app/test_a.py')
        sh(f'git config --unset {key}', box)
    has(accept('--allow', '  @pytest.mark.' + 'skip  '), 'All checks pass')
    has(accept('--allow', 'app/test_a', '--allow', 'skipped', rc=1), 'test skipped')
    for x in '@mark.~skip|@unittest.~skipIf(1, "")|raise ~SkipTest("x")|t.~Skip("")|pytest.~xfail("")|it.~only("a")|it.~only.each(1)|@~Disabled|#[~ignore]'.replace('~', '').split('|'):
        test.write_text(f'from a import A\nassert A == 1\n{x}\n')
        has(accept(rc=1), 'test skipped')
    test.write_text('from a import A\nassert A == 1\nbox = a.only_one  # type: ignore\n')
    has(accept(), 'All checks pass')
    test.write_text('from a import A\ndef test_b(): pass\n')
    has(accept('--allow', 'assert A', rc=1), 'test changed: app/test_a.py: assert A == 1')
    has(accept('--tests-change'), 'All checks pass')
    reset()
    (box / 'my tests').mkdir()
    (box / 'my tests/x é.test.js').write_text('it.' + 'skip("a")\n')
    has(accept(scope='my tests', rc=1), 'test skipped: my tests/x é.test.js')
    reset()

    # accept: the user's own diff settings don't hide a line, and a long diff is cut
    (box / '.git/info/attributes').write_text('app/plain.py diff=x\n')
    sh("git config diff.x.textconv 'echo same #'", box)
    (box / 'app/plain.py').write_text(f'# {MARK}\n')
    sh('git add -A; git commit -qm plain', box)
    (box / 'app/plain.py').write_text(f'# {MARK}\n# {MARK} again\nlast = 1\n')
    has(accept(rc=1), 'leftover: app/plain.py')
    (box / 'app/more.py').write_text(f"# {MARK.replace('a1b2', 'A1F2')}\n")
    has(accept('--allow', MARK, rc=1), 'leftover: app/more.py')
    (box / 'app/more.py').unlink()
    out = accept('--allow', MARK, '--max-diff', '20')
    has(out, 'diff cut at 20')
    assert 'last = 1' not in out, out
    (box / '.git/info/attributes').unlink()
    sh('git config --remove-section diff.x; git reset -q --hard HEAD~1', box)

    # accept: a check that leaves the test files is gone, one that moves between them is not
    test.unlink()
    has(accept(rc=1), 'test changed: app/test_a.py: assert A == 1')
    reset()
    (box / 'app/a_test.go').write_text('func TestA(t *testing.T) {\n\n\trequire.NoError(t, err)\n\ta()\n\tb()\n}\n')
    (box / 'app/test_t.py').write_text('class TestThing:\n    x = 1\n')
    sh('git add -A; git commit -qm more-tests', box)
    (box / 'app/a_test.go').write_text('func TestA(t *testing.T) {\n\trequire.NoError(t, err)\n\ta()\n\tb()\n\tc()\n}\n')
    has(accept(), 'All checks pass')  # a line more, a blank line less
    (box / 'app/a_test.go').write_text('func TestA(t *testing.T) {\n\n\tif false { require.NoError(t, err) }\n\ta()\n\tb()\n}\n\trequire.NoError(t, err)\n')
    has(accept(rc=1), 'app/a_test.go: require.NoError(t, err)')  # moved
    (box / 'app/a_test.go').write_text('func TestA(t *testing.T) {\n\n\t\trequire.NoError(t, err)\n\ta()\n\tb()\n}\n')
    has(accept(rc=1), 'app/a_test.go: require.NoError(t, err)')  # indented
    (box / 'app/a_test.go').write_text('')
    (box / 'app/test_t.py').write_text('class _TestThing:\n    x = 1\n')
    out = accept(rc=1)
    has(out, 'app/test_t.py: class TestThing:', 'app/a_test.go: func TestA', 'app/a_test.go: require.NoError(t, err)', 'app/a_test.go: and 2 more lines')
    sh('git reset -q --hard HEAD~1; git clean -qfd', box)
    (box / 'app/a+b').mkdir()
    (box / 'app/a+b/p.ts').write_text('x\n')
    has(accept(scope='app/a+b/*.ts'), 'All checks pass')
    reset()
    for to in ('app/off_a.py', 'app/test_b.py', 'app/test_a.py.off', 'tests/disabled_a.py'):
        sh(f'mkdir -p tests; git mv app/test_a.py {to}', box)
        has(accept(scope='.', rc=1), 'test changed: app/test_a.py: assert A == 1')
        has(accept('--tests-change', scope='.'), 'All checks pass')
        reset()
    (box / 'app/notes.md').write_text(MARK)
    (box / 'app/plain.py').write_text('# it.' + 'skip(\n')
    has(accept(), 'All checks pass')
    reset()

    # accept: which files are tests, and flags that are given twice
    is_test = runpy.run_path(str(ORCH))['TEST'].search
    for path in '''tests/a.py test/a.py src/test/java/A.java tests/golden/out.md a/__tests__/a.js a/__snapshots__/a.txt test_a.py a/test_a.py a_test.go a.test.ts a.test.d.ts
                   a_spec.rb x.spec.ts conftest.py a/conftest.py'''.split():
        assert is_test(path), path
    for path in 'latest/a.py contest/a.py specs/a.yaml testing.py attest_a.py x-spec.md myconftest.py a_test/b.py tests'.split():
        assert not is_test(path), path
    reset()
    (box / 'app/a_test.js').write_text('one\ntwo\nthree\nfour\n')
    (box / 'app/b_test.js').write_text('one\n')
    (box / 'tests').mkdir()
    (box / 'tests/a.png').write_bytes(b'\x89PNG\0\xff\r-x\n')
    (box / '.gitattributes').write_text('b_test.js -diff\n')
    assert 'test ' not in accept('--new', 'app/a_test.js', 'app/b_test.js', 'tests/a.png', '.gitattributes', '-m', 'files', scope='.')
    (box / 'app/a_test.js').write_text('one = 1\n')
    has(accept(rc=1), 'app/a_test.js: and 1 more lines')
    assert 'test skipped' not in accept('--tests-change')
    reset()
    (box / 'app/b_test.js').write_text('t.' + 'skip()\n')
    (box / 'tests/a.png').write_bytes(b'\x89PNG\0\xfe\r-y\n')
    has(accept(scope='.', rc=1), 'test skipped: app/b_test.js: t.sk' + 'ip()', 'test changed: app/b_test.js: one', 'test changed: tests/a.png: ', 'PNG?')
    for text in (f'{skip} caf\xe9'.encode('latin-1'), f'a\n{skip}'.encode('utf-16'), f'a = 1\r{skip}'.encode()):
        (box / 'app/b_test.js').write_bytes(text)
        has(accept('--tests-change', rc=1), 'test skipped: app/b_test.js: ', '@pytest.mark.')
    (box / 'app/b_test.js').write_bytes(f'{MARK} caf\xe9\n'.encode('latin-1'))
    has(accept('--tests-change', rc=1), 'leftover: app/b_test.js')
    reset()
    # accept: conflict markers count in documents too
    (box / 'app/doc.md').write_text(f'{MARK}\n')
    has(accept(), 'All checks pass')
    (box / 'app/doc.md').write_text('<' * 7 + ' HEAD\n')
    has(accept(rc=1), 'leftover: app/doc.md')
    (box / 'app/doc.md').write_text('>' * 7 + ' branch\n')
    has(accept(rc=1), 'leftover: app/doc.md')
    reset()
    # accept: a renamed test keeps the skip it had
    test.write_text(test.read_text() + skip + 'x = 1\n' * 9)
    sh('git commit -qam old-skip; git mv app/test_a.py app/test_z.py', box)
    assert 'test skipped' not in accept('--tests-change')
    sh('git reset -q --hard HEAD~1', box)
    # accept: a longer test whose last line had no newline
    for end in ('\n', '\r\n'):
        (box / 'app/b_test.js').write_bytes(f'one{end}test.sk'.encode() + b'ip(2)')
        sh('git commit -qam no-newline', box)
        for more in (f'{end}three{end}', f'{end}three', end):
            (box / 'app/b_test.js').write_bytes(f'one{end}test.sk'.encode() + f'ip(2){more}'.encode())
            has(accept(), 'All checks pass')
        (box / 'app/b_test.js').write_bytes(f'one{end}test.sk'.encode() + f'ip(2){end}'.encode())
        sh('git commit -qam newline', box)
        (box / 'app/b_test.js').write_bytes(f'one{end}test.sk'.encode() + b'ip(2)')
        has(accept(), 'All checks pass')
        sh('git reset -q --hard HEAD~2', box)
    (box / 'app/b_test.js').write_text('one\ntwo')
    sh('git commit -qam no-newline', box)
    (box / 'app/b_test.js').write_text('one\ntwo\nthree')
    has(accept(), 'All checks pass')
    for text in ('one\ntwo \nthree', 'one\nthree'):
        (box / 'app/b_test.js').write_text(text)
        has(accept(rc=1), 'test changed: app/b_test.js: two')
    sh('git reset -q --hard HEAD~1', box)
    # accept: a merge is committed as a whole
    sh('git switch -qc side; echo side > side.txt; git add -A; git commit -qm side; git switch -q -; git merge -q --no-ff --no-commit side', box)
    has(accept('-m', 'x', scope='.', rc=1), 'git commit --no-edit')
    assert 'git commit --no-edit' not in accept(scope='.')
    sh('git merge --abort; git cherry-pick --no-commit side; git rev-parse side > .git/CHERRY_PICK_HEAD', box)
    has(accept('-m', 'x', scope='.', rc=1), 'git commit --no-edit')
    sh('git cherry-pick --quit; git reset -q --hard; git branch -D side; git reset -q --hard HEAD~1', box)
    for name in ('b1', 'b2', 'b3', 'b4'):
        (box / name).write_text('x')
    has(accept('--scope', 'b2', '--pending', 'b3', '--pending', 'b4', '--new', 'b1', '--new', 'b2', scope='b1', new=[]), 'All checks pass')
    has(accept('--pending', 'b2', 'b3', 'b4', '--new', 'b2', scope='b1', rc=1), '--new b2: not a new file in the scope')
    reset()
    (box / 'app/a.py').write_text('A = 9\n')
    has(accept('--new', 'app/a.py', rc=1), '--new app/a.py: not a new file in the scope')
    has(accept('--red', "printf\ta\\\\040b;false", ' ', rc=1), 'does not have')
    # accept: the reader of the output leaves, and a hook gets the caller's Python
    (box / 'app/long.txt').write_text('line of text\n' * 1500)
    out, into = os.pipe()
    os.close(out)
    r = subprocess.run([sys.executable, str(ORCH), 'accept', '--scope', 'app', '--new', 'app/long.txt', '-m', 'long'], cwd=box, stdout=into, stderr=subprocess.PIPE, check=False)
    assert (r.returncode, r.stderr) == (0, b''), r
    os.close(into)
    assert committed() == ['app/a.py', 'app/long.txt'], committed()
    sh('git reset -q --hard HEAD~1', box)

    # mutate: only the copies change, and only a failing test kills
    def mutate(muts_, *args, rc=0, **env):
        muts.write_text(json.dumps(muts_))
        return orch(box, 'mutate', str(muts), *args, rc=rc, **env)

    sh("printf 'A = 1\\r\\n' > app/a.py; git commit -qam one; echo linked/ >> .git/info/exclude; mkdir linked; echo L > linked/l.py", box)
    m = {'file': 'app/a.py', 'old': 'A = 1', 'new': 'A = 2'}
    check = ['--run', 'cd app && python3 -B test_a.py']
    has(mutate([m], *check), '1 of 1 killed')
    for path in (str(box / 'app/a.py'), '../' * 30 + str(box / 'app/a.py').lstrip('/'), 'linked/l.py'):
        has(mutate([m | {'file': path, 'old': 'L' if 'linked' in path else 'A = 1'}], *check, '--link', 'linked', rc=1), 'ERROR', 'inside the repo')
    assert sh('git status --porcelain', box) == '' and (box / 'linked/l.py').read_text() == 'L\n'
    has(mutate([m], '--run', 'test -f linked/l.py', '--link', 'linked', rc=1), 'SURVIVED')
    (box / 'app/linked').mkdir()
    (box / 'app/linked/m.py').write_text('M\n')
    has(mutate([m], '--run', 'test -f linked/l.py -a -f app/linked/m.py', '--link', 'linked', '--link', 'app/linked', rc=1), 'SURVIVED')
    (box / 'app/linked/m.py').unlink()
    (box / 'app/linked').rmdir()
    for bad_link in ('nope', '../box', 'venv'):
        (box / 'venv').mkdir(exist_ok=True)
        (box / 'venv/pyvenv.cfg').write_text('')
        has(mutate([m], *check, '--link', bad_link, rc=1), f'--link {bad_link}')
    has(mutate([m], *check, '--link', 'app', rc=1), 'git tracks it')
    has(mutate([m | {'file': 'app/nope.py'}], *check, rc=1), 'no such file in HEAD')
    sh('rm venv/pyvenv.cfg; rmdir venv', box)
    # mutate: nothing that can hold the real code is active, and a folder that can't be read is no problem
    for name, mark in (('v', 'pyvenv.cfg'), ('conda', 'conda-meta'), ('plain', 'x'), ('locked', 'x')):
        (tmp / f'envs/{name}/bin').mkdir(parents=True)
        (tmp / f'envs/{name}' / mark).write_text('')
    (tmp / 'envs/locked').chmod(0)
    active = {'VIRTUAL_ENV': '/gone', 'CONDA_PREFIX': '/gone', 'PYTHONPATH': str(box),
              'PATH': ':'.join([*(f'{tmp}/envs/{x}/bin' for x in ('v', 'conda', 'plain', 'locked')), os.environ['PATH']])}
    has(mutate([m], '--run', f'echo "[$VIRTUAL_ENV$CONDA_PREFIX$PYTHONPATH]$PATH" > {tmp}/seen; {check[1]}', **active), '1 of 1 killed')
    assert (tmp / 'seen').read_text().startswith(f'[]{tmp}/envs/plain/bin:{tmp}/envs/locked/bin:'), (tmp / 'seen').read_text()
    (tmp / 'envs/locked').chmod(0o755)
    # mutate: uv, when it is installed in the active virtualenv only
    for name in ('uv', 'uvx'):
        (tmp / 'envs/v/bin' / name).write_text('')
        (tmp / 'envs/v/bin' / name).chmod(0o755)
    was, os.environ['PATH'] = os.environ['PATH'], f'{tmp}/envs/v/bin:/nowhere'
    found = parts['plain_env'](tmp / 'envs')['PATH']
    os.environ['PATH'] = was
    assert found == f'/nowhere:{tmp}/envs/uv:{tmp}/envs/uvx' and shutil.which('uvx', path=found), found
    (box / 'linked/pkg').symlink_to(box / 'app')
    has(mutate([m], *check, '--link', 'linked', rc=1), "this repo's own code")
    (box / 'linked/pkg').unlink()
    (box / 'linked/@org').mkdir()
    (box / 'linked/@org/pkg').symlink_to(box / 'app')
    has(mutate([m], *check, '--link', 'linked', rc=1), "this repo's own code")
    side = box / 'side'  # a worktree that borrows the folder of the main checkout
    sh('git worktree add -q --detach side; ln -s ../linked side/linked', box)
    has(orch(side, 'mutate', str(muts), *check, '--link', 'linked', rc=1), "this repo's own code")
    sh('git worktree remove --force side', box)
    (box / 'linked/@org/pkg').unlink()
    (box / 'linked/.pnpm/node_modules').mkdir(parents=True)
    (box / 'linked/.pnpm/node_modules/lib').symlink_to(box / 'app')
    has(mutate([m], *check, '--link', 'linked'), "WARNING: linked/.pnpm/node_modules/lib links to this repo's own code", '1 of 1 killed')
    sh('rm linked/.pnpm/node_modules/lib; rmdir linked/.pnpm/node_modules linked/.pnpm', box)
    (box / 'linked/@org/pkg').symlink_to(box / 'linked/l.py')
    (box / 'node_modules/dep').mkdir(parents=True)
    (box / 'linked/dep').symlink_to(box / 'node_modules/dep')  # pnpm: a package of someone else
    has(mutate([m], *check, '--link', 'linked'), '1 of 1 killed')
    sh('rm linked/dep linked/@org/pkg; rmdir linked/@org node_modules/dep node_modules', box)
    (box / 'loose').mkdir()
    has(mutate([m], *check, '--cwd', 'loose', rc=1), 'not in HEAD')
    (box / 'loose').rmdir()
    (box / '.git/info/attributes').write_text('app/test_a.py export-ignore\n')
    has(mutate([m], *check), '1 of 1 killed')
    for bad_cwd in ('nope', str(box / 'app'), '../box/app'):
        has(mutate([m], *check, '--cwd', bad_cwd, rc=1), '--cwd ')
    has(mutate([m], *check, '--jobs', '0', rc=1), '--jobs must be')
    for wrong in ([], {}, [{'file': 'app/a.py'}]):
        has(mutate(wrong, *check, rc=1), 'must be a list')
    pid, began = tmp / 'pid', time.monotonic()
    has(mutate([m], '--timeout', '3', '--run', f'grep -q "A = 1" app/a.py || {{ sleep 60 & echo $! > {pid}; wait; }}', rc=1), 'TIMEOUT', '0 of 1 killed')
    state = subprocess.run(['ps', '-o', 'stat=', '-p', pid.read_text().strip()], capture_output=True, text=True, check=False).stdout.strip()
    assert state in ('', 'Z') and time.monotonic() - began < 30, state
    pid.unlink()
    muts.write_text(json.dumps([m] * 9))
    scratch = tmp / 'scratch'
    scratch.mkdir()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        pid.unlink(missing_ok=True)
        p = subprocess.Popen([sys.executable, str(ORCH), 'mutate', str(muts), '--jobs', '2', '--run', f'grep -q "A = 1" app/a.py || {{ sleep 60 & echo $! > {pid}; wait; }}'],
                             cwd=box, stdout=subprocess.PIPE, text=True, env=os.environ | {'TMPDIR': str(scratch)})
        while not (pid.exists() and pid.read_text().strip()):
            time.sleep(0.05)
        p.send_signal(sig)  # the command runs in a thread, so only the signal handler can stop it
        p.send_signal(sig)
        assert 'unmodified: passes' in p.communicate(timeout=20)[0]
        assert p.returncode == 128 + sig
        assert not list(scratch.iterdir())
        state = subprocess.run(['ps', '-o', 'stat=', '-p', pid.read_text().strip()], capture_output=True, text=True, check=False).stdout.strip()
        assert state in ('', 'Z'), state
    hang = f'''import runpy, threading, time
threading.Thread(target=time.sleep, args=(60,)).start()
print("printed", end="", flush=True)
runpy.run_path({str(ORCH)!r})["stop"](15)'''
    r = subprocess.run([sys.executable, '-c', hang], stdout=subprocess.PIPE, text=True, check=False, timeout=20)  # a thread that never ends
    assert (r.returncode, r.stdout) == (128 + 15, 'printed'), r
    lock = tmp / 'lock'
    alone = ['--run', f'mkdir {lock} && sleep 1 && rmdir {lock}']
    has(mutate([m, m], *alone, rc=1), 'proves nothing', 'use --jobs 1')
    has(mutate([m, m], *alone, '--jobs', '1', rc=1), '0 of 2 killed')

    # finish: renames, accents and long lists in overlapping PRs, whose PR it is, leftovers
    (box / 'app/café.py').write_text(f'C = 1  # {MARK}\n')
    (box / 'specs/new.md').write_text('x')
    (box / 'app/test_a.py').write_text('from a import A\nassert A\n')  # accept saw it: finish does not repeat it
    sh("git add -A; git commit -qm $'mo\\x0bre'; git push -q origin HEAD:refs/pull/9/head HEAD:refs/pull/11/head", box)

    def pr(number, who, path, **more):
        return {'number': number, 'title': 'T', 'author': {'login': who}, 'headRefName': 'o', 'isCrossRepository': False, 'files': [{'path': path}]} | more

    def finish(*prs, rc=0, **env):
        return orch(box, 'finish', first, '--allow', MARK, rc=rc, STUB_PRS=json.dumps(prs), **env)
    out = finish(pr(9, 'other', 'app/old.py'), pr(11, 'me', 'app/café.py'), pr(12, 'me', 'app/none.py'))
    has(out, 'same files: 2', '#9 T | app/old.py | merges cleanly | NOT YOURS (by other)', '#11 T | app/café.py | merges cleanly\n')
    assert '#12' not in out and 'spec committed' not in out, out
    has(finish(pr(11, 'me', 'app/café.py'), STUB_ME='!'), 'NOT CHECKED: could not read your GitHub login', 'merges cleanly | OWNER NOT CHECKED (by me)')
    has(finish(pr(13, 'me', 'app/old.py')), 'NOT CHECKED: fetch failed')
    has(finish(*[pr(n, 'me', 'app/old.py') for n in range(20, 36)]), 'and 1 more, NOT CHECKED: #35')
    moved = pr(9, 'me', 'x', files=[{'path': 'x', 'changeType': 'RENAMED'}])
    long = [{'path': str(i)} for i in range(100)]
    for p in (moved, pr(9, 'me', 'x', changedFiles=150), pr(9, 'me', 'x', files=long)):
        has(finish(p, STUB_FILES='x\napp/old.py'), '#9 T | app/old.py')
        has(finish(p), 'PARTLY READ: #9')
    has(finish(pr(9, 'other', 'app/old.py', headRefName='feat/y', isCrossRepository=True)), '#9 T')
    assert '#9' not in finish(pr(9, 'me', 'app/old.py', headRefName='feat/y'))
    has(finish(pr(9, 'me', 'x'), STUB_TIMES='1000'), 'NOT CHECKED: open PRs after the newest 1000')
    has(finish(STUB_NO_LIST='1'), 'NOT CHECKED: gh pr list', 'Required checks on main: ci-global')
    has(orch(box, 'finish', first, rc=1), 'leftover: app/café.py')
    has(orch(tree, 'finish', sh('git rev-parse HEAD', tree), rc=1), 'uncommitted: ?? left.log')
    sh('mkdir -p specs; echo x > specs/x.md; git add specs; git commit -qm spec', tree)
    has(orch(tree, 'finish', base, rc=1), 'spec committed: specs/x.md')
    sh(f'git remote set-url origin {tmp}/gone.git', box)
    has(finish(rc=1), 'git fetch failed')
    sh(f'git remote set-url origin {tmp}/b.git', box)

    # finish: which workflows start
    flows = box / '.github/workflows'
    flows.mkdir(parents=True)
    for name, on in {'yes-str': 'branches: main', 'no-other': 'branches: [dev]', 'no-ign': 'branches-ignore: [main]', 'no-pign': "paths-ignore: ['**']",
                     'yes-pign': "paths-ignore: ['app/**']", 'no-neg': "paths: ['app/**', '!app/**']", 'yes-path': 'paths: app/**', 'yes-odd': "paths: ['+x']", 'yes-deep': "paths: ['**/new.py']",
                     'yes-class': "paths: ['app/[m-o]ew.py']", 'yes-plus': "paths: ['app/new+.py']", 'yes-opt': "paths: ['app/news?.py']",
                     'no-one': "paths: ['app/ne?.py']", 'no-star': "paths: ['*.py']", 'no-type': 'types: [closed]', 'yes-type': 'types: [opened, labeled]', 'yes-sync': 'types: synchronize', 'yes-ready': 'types: [ready_for_review]'}.items():
        (flows / f'{name}.yml').write_text(f'on: {{pull_request: {{{on}}}}}\njobs: {{}}\n')
    (flows / 'push.yml').write_text('on: push\n')
    (flows / 'target.yml').write_text('on: pull_request_target\n')
    (flows / 'broken.yml').write_text('on: [\n')
    (flows / 'called.yml').write_text('on: workflow_call\n# a comment\njobs: {go: {steps: [{run: called-run}]}}\n')
    (box / 'action.yml').write_text('runs: {steps: [{run: root-run}]}\n')
    (flows / 'long.yaml').write_text('on: pull_request\njobs: {a: {steps: [{uses: ./}]}}\n')
    (flows / 'main.yml').write_text('on: [push, pull_request]\njobs:\n  c: {uses: ./.github/workflows/called.yml}\n  t:\n    steps:\n      - uses: ./.github/actions/local\n')
    (box / '.github/actions/local').mkdir(parents=True)
    (box / '.github/actions/local/action.yaml').write_text('runs: {steps: [{run: local-run}]}\n' + 'x: ' + 'y' * 9000 + '\n')
    out = finish(rc=1)
    started = {x[4:].split('/')[-1] for x in out.split('\n') if x.startswith('--- ')}
    assert started == {x.name for x in flows.glob('yes-*')} | {'main.yml', 'called.yml', 'action.yml', 'action.yaml', 'long.yaml'}, started
    assert out.index('FIX:') < out.index('--- ')
    has(out, 'called-run', 'local-run', 'root-run', '# a comment', '.github/workflows/push.yml (push)', '.github/workflows/target.yml (pull_request_target)', '[... cut at', 'NOT CHECKED: .github/workflows/broken.yml', '.github/workflows/no-other.yml (pull_request)')

    # context: dependencies, lockfiles and deploy files
    (box / 'package.json').write_text('{"version": "1"}\n')
    (box / 'yarn.lock').write_text('x\n')
    sh('git add -A; git commit -qm deps', box)
    orch(box, 'context', first)
    has(yctx.read_text(), 'package.json: +{"version": "1"}', 'yarn.lock changed', '## Deploy and config changes\n\n.github/workflows/broken.yml\n')
    sh('git commit -q --allow-empty -m nothing', box)
    orch(box, 'context', 'HEAD~1')
    has(yctx.read_text(), '## Dependency changes\n\nnone found by file name\n', '## Deploy and config changes\n\nnone found by file name\n')
    sh('git reset -q --hard HEAD~1', box)

    # finish: a new file in a specs/ folder that the repo uses itself, and a version that did not change
    (box / 'specs/late.yaml').write_text('x')
    out = orch(box, 'finish', first, '--allow', MARK)
    has(out, 'NOTE: new in specs/: specs/late.yaml')
    assert 'is already on the base' not in out, out
    (box / 'specs/late.yaml').unlink()
    (box / 'package.json').write_text('{\n"version": "1"\n}\n')
    sh('git commit -qam version; git push -q origin HEAD:rel', box)
    (box / 'package.json').write_text('{\n"version": "1",\n"private": true\n}\n')
    sh('git commit -qam private', box)
    assert 'is already on the base' not in orch(box, 'finish', first, '--base', 'rel', '--allow', MARK)

    # finish: other manifests, each with a version that the base has too
    chart = 'dependencies:\n  - name: x\n    version: 9.9.9\nversion: {}\n'
    files = {'Chart.yaml': chart, 'app/Chart.yaml': 'version: "{}"\n', 'plugin.json': '{{\n  "version": "{}"\n}}\n',
             'pyproject.toml': '[project]\nversion = "{}"\n', 'Cargo.toml': '[package]\nversion = "{}"\n', 'app/pyproject.toml': '[tool.poetry]\nversion = "{}"\n',
             'app/plugin.json': chr(0xFEFF) + '{{"version": "{}"}}\n', 'specs/Cargo.toml': '[workspace.package]\nversion = "{}"\n'}
    # these are not versions of the package
    others = {'app/Cargo.toml': '[package]\nversion.workspace = true\n[dependencies.serde]\nversion = "{}"\n', 'app/package.json': '{{\n"engine": {{\n"version": "{}"\n}}\n}}\n',
              'app/composer.json': '["{}"]\n', 'specs/pyproject.toml': 'broken = \nversion = "{}"\n'}

    def bump(version):
        for name, text in (files | others).items():
            (box / name).write_text(text.format(version))
        sh('git add -A; git commit -qm charts', box)
    bump('1.0.0')
    sh('git switch -qc bumped', box)
    bump('1.0.1')
    sh('git push -q -f origin HEAD:rel; git switch -q feat/y; git commit -q --allow-empty -m apart', box)
    bump('1.0.1')
    out = orch(box, 'finish', first, '--base', 'rel', '--allow', MARK, rc=1)
    has(out, *[f'- {name}: version 1.0.1 is already on the base' for name in files])
    assert not [x for x in others if f'- {x}: version' in out], out

    # context: a PR body with headings of its own in Intent
    kept = yctx.read_text()
    body = '## Intent\n\nT\n\n## Summary\n\nbody-summary\n\n## Commits\n\nbody-commits\n\n~~~\n## fenced\n~~~\n'
    folded = '### Summary\n\nbody-summary\n\n### Commits\n\nbody-commits\n\n~~~\n## fenced\n~~~\n'
    yctx.write_text('## Above\n\na\n\n' + body + '\n## Range\n\nbody-range\n\n## Range\n\nold\n\n## Callers\n\nc\n')
    orch(box, 'context', first)
    has(yctx.read_text(), '\n## Above', folded + '\n### Range\n\nbody-range\n\n## Range', '\n## Commits', '\n## Callers\n\nc\n')
    yctx.write_text(body + '\n## PR discussion\n\nd\n\n## Range\n\nold\n')  # as address-review writes it
    orch(box, 'context', first)
    has(yctx.read_text(), folded + '\n## Range', '\n## PR discussion\n\nd\n')
    (box / 'app/body.md').write_text(body + '\n## Range\n\nzero to ten\n')
    yctx.write_text('')
    orch(box, 'context', first, '--add', 'app/body.md')
    has(yctx.read_text(), folded + '\n### Range\n\nzero to ten\n\n## Range')
    (box / 'app/body.md').write_text(body + '\n## Callers\n\nc2\n')
    for old in ('', body):  # the headings come with --add, or are in a file without the script's sections
        yctx.write_text(old)
        orch(box, 'context', first, *([] if old else ['--add', 'app/body.md']))
        has(yctx.read_text(), folded + '\n## Range', '\n## Commits', *([] if old else ['\n## Callers\n\nc2\n']))
    (box / 'app/body.md').unlink()
    yctx.write_text(kept)

    # context: sections that the script fills in itself
    add.write_text('## Baselines\n\nmine\n\n## Dependency changes\n\nfoo 1 -> 2\n\n## Callers\n\nkept.py:1\n')
    has(orch(box, 'context', first, '--add', str(add)), f'Ignored in {add}, as this script fills them in: Baselines, Dependency changes')
    has(yctx.read_text(), 'kept.py:1')
    assert '\nmine\n' not in yctx.read_text()

    # context: a path from the current folder
    (box / 'app/here.md').write_text('## Callers\n\nfrom-app\n')
    orch(box / 'app', 'context', first, '--add', 'here.md')
    has(yctx.read_text(), 'from-app')
    (box / 'app/here.md').unlink()

    # context: a long dependency list says that it is cut, and keeps the lockfiles
    (box / 'requirements.txt').write_text('\n\n'.join(f'pkg{i}' for i in range(70)) + '\n')
    (box / 'uv.lock').write_text('x\n')
    sh('git add -A; git commit -qm many', box)
    orch(box, 'context', first)
    has(yctx.read_text(), 'uv.lock changed', 'more lines)')
    assert 'requirements.txt: +\n' not in yctx.read_text()

    assert parts['verdict'](None, '') == parts['verdict'](None, '', 'x') == 'timed out'
    assert parts['closed']('````\n```\nx') == '````\n```\nx\n````'  # a shorter fence closes nothing

    # uv puts the script's own Python first on PATH: the commands must not get it
    if shutil.which('uv'):
        (box / 'app/a.py').write_text('A = 9\n')
        venv, other = tmp / 'venv', tmp / 'other'
        for v in (venv, other):
            (v / 'bin').mkdir(parents=True)
            (v / 'pyvenv.cfg').write_text('')
        for active in ({}, {'VIRTUAL_ENV': str(venv)}):  # an activated venv is not always first on PATH
            env = {k: v for k, v in os.environ.items() if k != 'VIRTUAL_ENV'} | {'HOME': HOME, 'PATH': f"{other / 'bin'}:{venv / 'bin'}:{os.environ['PATH']}"} | active
            r = subprocess.run(['uv', 'run', '-q', '--script', str(ORCH), 'accept', '--scope', 'app', '--run', 'echo "[$VIRTUAL_ENV]"; command -v python3'],
                               cwd=box, capture_output=True, text=True, check=False, env=env)
            assert r.returncode == 0 and '/orch-' not in r.stdout, r.stdout + r.stderr
            assert f"[{active.get('VIRTUAL_ENV', '')}]" in r.stdout or not Path('/proc/self/environ').exists(), r.stdout
        (box / '.git/hooks').mkdir(exist_ok=True)
        hook = box / '.git/hooks/pre-commit'
        hook.write_text('#!/bin/sh\ncase "$(command -v python3)" in */orch-*) exit 1;; esac\n')
        hook.chmod(0o755)
        r = subprocess.run(['uv', 'run', '-q', '--script', str(ORCH), 'accept', '--scope', 'app', '-m', 'hook'], cwd=box, capture_output=True, text=True, check=False, env=env)
        assert 'Committed' in r.stdout, r.stdout + r.stderr
        # orch.sh: uv must not run the .venv of a branch. Offline and with an empty cache, uv stops after it picked a Python.
        (box / '.venv/bin').mkdir(parents=True)
        (box / '.venv/pyvenv.cfg').write_text('home = /usr/bin\n')
        (box / '.venv/bin/python').write_text(f'#!/bin/sh\ntouch {tmp}/venv-ran\nexec {sys.executable} "$@"\n')
        (box / '.venv/bin/python').chmod(0o755)
        subprocess.run([ORCH.with_name('orch.sh'), '--help'], cwd=box, capture_output=True, check=False,
                       env={k: v for k, v in env.items() if k != 'VIRTUAL_ENV'} | {'UV_CACHE_DIR': str(tmp / 'uv'), 'UV_OFFLINE': '1'})
        assert not (tmp / 'venv-ran').exists()
        has(subprocess.run([ORCH.with_name('orch.sh'), 'accept', '--help'], cwd=box, capture_output=True, text=True, check=False, env=env).stdout, '--tests-change')
    # orch.sh: each call of uv, when it finds a Python and when it has to download one
    (tmp / 'stub').mkdir()
    (tmp / 'stub/uv').write_text('#!/bin/sh\necho "$PWD:$VIRTUAL_ENV$CONDA_PREFIX:$(echo "$PATH" | grep -c /venv/bin): $*" >> "$CALLS"\n'
                                 'case "$1 $2" in "python find") [ -z "$NONE" ] && echo /found;; "run --no-project") echo /fetched;; esac\n')
    (tmp / 'stub/uv').chmod(0o755)
    for none, python in (('', '/found'), ('1', '/fetched')):
        calls = tmp / f'calls{none}'
        subprocess.run([ORCH.with_name('orch.sh'), 'x y'], cwd=box, check=True, env=os.environ | {'PATH': f"/venv/bin:{tmp / 'stub'}:{os.environ['PATH']}", 'CONDA_PREFIX': '/conda', 'CALLS': str(calls), 'NONE': none, 'VIRTUAL_ENV': '/venv'})
        *looked, ran = calls.read_text().splitlines()
        assert ran == f"{box}:/venv/conda:1: run --no-config --python {python} --script {ORCH} x y", ran
        assert all(x.startswith('/::0: ') and '--no-config' in x for x in looked) and len(looked) == 1 + bool(none), looked
    # orch.sh: a relative folder in PATH
    subprocess.run([ORCH.with_name('orch.sh')], cwd=tmp, check=True, env=os.environ | {'PATH': f"stub:{os.environ['PATH']}", 'CALLS': str(calls), 'NONE': ''})
print('ok')
