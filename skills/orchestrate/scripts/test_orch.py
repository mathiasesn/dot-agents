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
import time
from pathlib import Path

# A git hook sets GIT_DIR and GIT_INDEX_FILE: with them, this test changes the real repo.
for k in [k for k in os.environ if k.startswith('GIT_')]:
    del os.environ[k]
MARK = '[DEBUG-' + 'a1b2]'  # in two parts, so that orch finish does not report this file
ORCH = Path(__file__).with_name('orch.py')
GH = """#!/usr/bin/env python3
import json, os, sys
a = ' '.join(sys.argv[1:])
if a.startswith('api user'): print('me')
elif a.startswith('pr view'): print(os.environ['STUB_PR'])
elif a.startswith('pr list'): print(os.environ.get('STUB_HEAD' if '--head' in a else 'STUB_PRS', '[]'))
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
    calc.write_text(f'LIMIT = 10  # {MARK}\n\n\ndef total(a, b):\n    return a + b\n')
    test.write_text(test.read_text().replace('assert total(2, 0) == 2\n', ''))
    (tree / 'stray.txt').write_text('x')
    out = orch(tree, 'accept', '--scope', 'app', '--run', run_test, '-m', 'x', rc=1)
    has(out, 'outside the scope: ?? stray.txt', 'leftover: app/calc.py', 'check removed or changed: app/test_calc.py: assert total(2, 0) == 2')
    sh('git show HEAD:app/test_calc.py > app/test_calc.py', tree)
    calc.write_text(calc.read_text().replace(f'  # {MARK}', '') + '\n\ndef small(a):\n    return a < LIMIT\n')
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
    has(out, '[ci.yml / test] in app: pytest -q', '[ci.yml / go] in app: ruff check', 'only prepares the runner: [ci.yml / test] sudo apt-get update', 'Open PRs on the same files: none', 'Required checks on main: ci-global', 't: fix: add')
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

    def accept(*args, rc=0, scope='app', **env):
        return orch(box, 'accept', '--scope', *([scope] if isinstance(scope, str) else scope), *args, rc=rc, **env)

    def reset():
        sh('git reset -q --hard; git clean -qfd', box)

    # start --here: a dirty tree, someone else's PR, bad files, and a spec that arrives when the context file exists
    (box / 'app/a.py').write_text('A = 2\n')
    has(orch(box, 'start', '--here', rc=1), 'STOP: uncommitted changes', 'app/a.py')
    sh('git commit -qam two', box)
    tip = sh('git rev-parse HEAD', box)
    held = {'number': 8, 'author': {'login': 'other'}, 'commits': [{'oid': tip}]}
    has(orch(box, 'start', '--here', rc=3, STUB_HEAD=json.dumps([held])), 'PR #8 by other is not yours')
    orch(box, 'start', '--here', STUB_HEAD=json.dumps([held | {'commits': [{'oid': 'f' * 40}]}]))
    orch(box, 'start', '--here', STUB_HEAD=json.dumps([held | {'author': {'login': 'me'}}]))
    fork = {'number': 7, 'author': {'login': 'me'}, 'headRefName': 'feat/y', 'baseRefName': 'main', 'isCrossRepository': True}
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(fork)), 'gh pr checkout 7')
    has(orch(box, 'start', '--here', '--spec', 'nope.md', rc=1), 'cannot read')
    spec, note = tmp / 's.md', tmp / 'i.md'
    spec.write_text(SPEC)
    yctx.write_text('# My title\n\n' + yctx.read_text())
    note.write_text('TASK: top line\n\n## Success criteria\n\nfast\n\n```sh\nopen fence\n')
    for _ in range(2):
        orch(box, 'start', '--here', '--spec', str(spec), '--intent', str(note), '--keep-session')
    text = yctx.read_text()
    has(text, '# My title\n\n## Intent', f'Spec: {spec}', 'total(2, 2) is 4', 'TASK: top line', '### Success criteria\n\nfast')
    assert text.count('total(2, 2) is 4') == 1, text

    # context: a lone fence in a commit body or an added file leaves the other sections alone
    add.write_text('lead line\n\n## Callers\n\na.py:1\n')
    sh('''git commit -q --allow-empty -m fence -m '```' -m '## Not a section' ''', box)
    orch(box, 'context', first, '--add', str(add))
    has(orch(box, 'context', first), 'Still missing: Wrapping control flow, Sibling files, Dependency source.')
    assert '\n## Not a section' not in yctx.read_text()
    has(yctx.read_text(), '# My title', 'lead line', '\n## Callers\n\na.py:1', '\n## Range\n', '\n## Deploy and config changes\n')

    # accept: what the commands can hide
    (box / 'app/a.py').write_text('A = 3\n')
    has(accept('--run', 'false | cat', '-m', 'x', rc=1), 'fails: false | cat')
    has(accept('--red', 'true', '-m', 'x', rc=1), 'should fail but passes')
    has(accept('--red', 'no-such-command', '-m', 'x', rc=1), 'could not run')
    has(accept('--run', 'echo x > made.txt', '-m', 'x', rc=1), 'outside the scope: ?? made.txt')
    (box / 'made.txt').unlink()
    accept('--run', 'echo x > app/uv.lock', '-m', 'lock')
    assert committed() == ['app/a.py', 'app/uv.lock'], committed()
    hook = box / '.git/hooks/pre-commit'
    hook.write_text('#!/bin/sh\necho no-way; exit 1\n')
    hook.chmod(0o755)
    (box / 'app/a.py').write_text('A = 4\n')
    has(accept('-m', 'x', rc=1), 'REJECTED, the commit failed', 'no-way')
    hook.unlink()

    # accept: scopes
    for good in ('.', './app/a.py', str(box / 'app/a.py'), 'app/', 'app/*.py', '**/a.py'):
        has(accept(scope=good), 'All checks pass')
    (box / 'app/sub/deep.py').write_text('D = 1\n')
    has(accept(scope='app/*.py', rc=1), 'outside the scope: ?? app/sub/deep.py')
    reset()
    for d in ('[id]', 'd'):
        (box / 'app' / d).mkdir()
        (box / 'app' / d / 'p.ts').write_text('x\n')
    accept('--pending', 'app/d', '-m', 'one', scope='app/[id]/p.ts')
    assert committed() == ['app/[id]/p.ts'], committed()
    reset()

    # accept: a move that was rejected once, and specs/
    sh('mv app/old.py app/new.py', box)
    accept('--run', 'false', '-m', 'x', rc=1)
    accept('-m', 'move')
    assert committed() == ['app/new.py', 'app/old.py'], committed()
    (box / 'specs/plan.md').write_text('x')
    has(accept('-m', 'x', scope='specs', rc=1), 'no changes inside the scope')
    (box / 'specs/api.yaml').write_text('v: 2\n')
    has(accept('-m', 'x', rc=1), 'outside the scope: M specs/api.yaml')
    accept('-m', 'api', scope='specs')
    assert committed() == ['specs/api.yaml'], committed()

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
    has(accept('--allow', 'pytest.mark.' + 'skip'), 'All checks pass')
    test.write_text('from a import A\n' + '@pytest.mark.skipif(not A, reason="")\ndef test_b(): pass\n')
    has(accept('--allow', 'assert A', rc=1), 'check removed or changed: app/test_a.py: assert A == 1')
    has(accept('--tests-change'), 'All checks pass')
    reset()
    (box / 'my tests').mkdir()
    (box / 'my tests/x é.test.js').write_text('it.' + 'skip("a")\n')
    has(accept(scope='my tests', rc=1), 'test skipped: my tests/x é.test.js')
    reset()

    # mutate: only the copies change, and only a failing test kills
    def mutate(muts_, *args, rc=0):
        muts.write_text(json.dumps(muts_))
        return orch(box, 'mutate', str(muts), *args, rc=rc)

    sh("printf 'A = 1\\r\\n' > app/a.py; git commit -qam one; echo linked/ >> .git/info/exclude; mkdir linked; echo L > linked/l.py", box)
    m = {'file': 'app/a.py', 'old': 'A = 1', 'new': 'A = 2'}
    check = ['--run', 'cd app && python3 -B test_a.py']
    has(mutate([m], *check), '1 of 1 killed')
    for path in (str(box / 'app/a.py'), '../' * 30 + str(box / 'app/a.py').lstrip('/'), 'linked/l.py'):
        has(mutate([m | {'file': path, 'old': 'L' if 'linked' in path else 'A = 1'}], *check, '--link', 'linked', rc=1), 'ERROR', 'inside the repo')
    assert sh('git status --porcelain', box) == '' and (box / 'linked/l.py').read_text() == 'L\n'
    has(mutate([m], '--run', 'test -f linked/l.py', '--link', 'linked', rc=1), 'SURVIVED')
    for bad_link in ('nope', '../box', 'venv'):
        (box / 'venv').mkdir(exist_ok=True)
        (box / 'venv/pyvenv.cfg').write_text('')
        has(mutate([m], *check, '--link', bad_link, rc=1), f'--link {bad_link}')
    has(mutate([m], *check, '--link', 'app', rc=1), 'git tracks it')
    sh('rm venv/pyvenv.cfg; rmdir venv', box)
    for wrong in ([], {}, [{'file': 'app/a.py'}]):
        has(mutate(wrong, *check, rc=1), 'must be a list')
    pid, began = tmp / 'pid', time.monotonic()
    has(mutate([m], '--timeout', '3', '--run', f'grep -q "A = 1" app/a.py || {{ sleep 60 & echo $! > {pid}; wait; }}', rc=1), 'TIMEOUT', '0 of 1 killed')
    state = subprocess.run(['ps', '-o', 'stat=', '-p', pid.read_text().strip()], capture_output=True, text=True, check=False).stdout.strip()
    assert state in ('', 'Z') and time.monotonic() - began < 30, state
    lock = tmp / 'lock'
    alone = ['--run', f'mkdir {lock} && sleep 1 && rmdir {lock}']
    has(mutate([m, m], *alone, rc=1), 'proves nothing', 'use --jobs 1')
    has(mutate([m, m], *alone, '--jobs', '1', rc=1), '0 of 2 killed')

    # finish: renames and accents in overlapping PRs, whose PR it is, leftovers, new specs
    (box / 'app/café.py').write_text(f'C = 1  # {MARK}\n')
    (box / 'specs/new.md').write_text('x')
    sh('git add -A; git commit -qm more; git push -q origin HEAD:refs/pull/9/head HEAD:refs/pull/11/head', box)
    prs = json.dumps([{'number': 9, 'title': 'Old', 'author': {'login': 'other'}, 'headRefName': 'o', 'files': [{'path': 'app/old.py'}]},
                      {'number': 11, 'title': 'Acc', 'author': {'login': 'me'}, 'headRefName': 'p', 'files': [{'path': 'app/café.py'}]}])
    out = orch(box, 'finish', first, rc=1, STUB_PRS=prs)
    has(out, '#9 Old | app/old.py | merges cleanly | NOT YOURS (by other)', '#11 Acc | app/café.py | merges cleanly\n', 'leftover: app/café.py', 'spec committed: specs/new.md')
    assert 'committed: specs/api.yaml' not in out, out
    has(orch(box, 'finish', first, '--allow', MARK, rc=1), 'spec committed')
    sh('git rm -q specs/new.md; git commit -qm clean', box)
    assert 'FIX:' not in orch(box, 'finish', first, '--allow', MARK)

    # finish: which workflows start, and which steps may run here
    flows = box / '.github/workflows'
    flows.mkdir(parents=True)
    step = 'jobs: {j: {steps: [{run: %s}]}}\n'
    for name, on in {'str': 'branches: main', 'other': 'branches: [dev]', 'ign': 'branches-ignore: [main]', 'pign': "paths-ignore: ['**']",
                     'neg': "paths: ['app/**', '!app/**']", 'path': 'paths: app/**'}.items():
        (flows / f'{name}.yml').write_text(f'on: {{pull_request: {{{on}}}}}\n' + step % f'run-{name}')
    for i, on in enumerate(('workflow_call', '[workflow_call]')):
        (flows / f'call{i}.yml').write_text(f'on: {on}\n' + step % f'called-{i}')
    (flows / 'broken.yml').write_text('on: [\n')
    (flows / 'main.yml').write_text('''on: pull_request
jobs:
  c0: {uses: ./.github/workflows/call0.yml}
  c1: {uses: ./.github/workflows/call1.yml, if: github.actor == 'x'}
  far: {uses: org/repo/.github/workflows/x.yml@v1}
  t:
    steps:
      - uses: ./.github/actions/local
      - run: npm publish
        if: github.event_name == 'push'
      - run: |
          sudo apt-get install \\
            ffmpeg
          pytest -q
      - run: npx playwright install && npx playwright test
      - run: docker run --rm img pytest
      - run: pytest --junitxml="$RUNNER_TEMP/r.xml"
      - run: npx playwright install --with-deps
''')
    out = orch(box, 'finish', first, '--allow', MARK, rc=1)
    has(out, 'run-str', 'run-path', 'called-0', "CONDITIONAL [main.yml / t] in .: npm publish | only if: github.event_name == 'push'",
        "called-1 | only if: github.actor == 'x'", 'pytest -q', 'npx playwright test', 'docker run --rm img pytest', 'r.xml" | needs runner variables',
        'only prepares the runner: [main.yml / t] npx playwright install --with-deps', 'main.yml / t uses ./.github/actions/local',
        'main.yml / far uses org/repo', 'NOT CHECKED: .github/workflows/broken.yml')
    for gone in ('run-other', 'run-ign', 'run-pign', 'run-neg'):
        assert gone not in out, f'{gone} in:\n{out}'
print('ok')
