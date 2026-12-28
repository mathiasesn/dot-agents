#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Runs orch.py against throwaway repos, with a stub gh."""
import contextlib
import itertools
import json
import os
import re
import runpy
import shlex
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
if a.startswith('api user'): print(os.environ.get('STUB_ME', 'me'))
elif os.environ.get('STUB_DOWN'): sys.exit(os.environ['STUB_DOWN'])
elif a.startswith('pr view --json'):
    print(os.environ['STUB_VIEW']) if 'STUB_VIEW' in os.environ else sys.exit('no pull requests found for branch')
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


@contextlib.contextmanager
def case(name):
    try:
        yield
    except AssertionError as e:
        e.add_note(f'case {name}')
        raise


def drift(out, pin):
    assert f'PROTECTED TESTS CHANGED since {pin}' in out.splitlines(), out
    rows = re.findall(r'^- (.+) \(([^()]*)\)$', out, re.MULTILINE)
    assert len(rows) == len(dict(rows)), out
    return {path: [w.strip() for w in where.split(',')] for path, where in rows}


def unchanged(out, pin, paths):
    head = f'Protected tests unchanged since {pin}: '
    has(next((x for x in out.splitlines() if x.startswith(head)), head + '(no such line)\n' + out), *paths)


def records(ctx):
    lines = ctx.read_text().splitlines()
    at = [i for i, x in enumerate(lines) if x.startswith('## ') and x[3:].strip() == 'Protected tests']
    assert len(at) == 1, ctx.read_text()
    return [x for x in itertools.takewhile(lambda x: not x.startswith('## '), lines[at[0] + 1:]) if x.strip()]


def snapshot(tree, ctx):
    return (sh('git rev-parse HEAD', tree), sh('git ls-files -s', tree),
            {f.name: f.read_bytes() for f in (tree / 'app').iterdir() if f.is_file()}, ctx.read_bytes())


def not_recorded(tree, ctx, *args, names=()):
    before = ctx.read_bytes()
    has(orch(tree, 'tests', *args, rc=1), 'NOT RECORDED:', *names)
    assert ctx.read_bytes() == before, f'{args}: the context file changed'


def protected_tests(tmp):
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'  # an edit of the same size in the same second keeps a stale .pyc
    (tmp / 'spy').mkdir()
    (tmp / 'spy/git').write_text(f"""#!/bin/sh
echo "$*" >> "$SPY_LOG"
case "$*" in *'--literal-pathspecs diff'*) [ -z "$SPY_FAIL" ] || exit "$SPY_FAIL";; esac
exec {shutil.which('git')} "$@"
""")
    (tmp / 'spy/git').chmod(0o755)
    log = tmp / 'git.log'
    spy = {'PATH': f"{tmp / 'spy'}:{os.environ['PATH']}", 'SPY_LOG': str(log), 'SPY_FAIL': ''}

    def logged(cwd, *args):
        log.write_text('')
        out = orch(cwd, *args, **spy)
        assert log.read_text(), 'the git spy was not used'
        return out, log.read_text()

    repo = tmp / 'p'
    (repo / 'app').mkdir(parents=True)
    (repo / '.gitignore').write_text('__pycache__/\n')
    (repo / 'app/calc.py').write_text('def total(a, b):\n    return a - b\n')
    (repo / 'app/test_calc.py').write_text('from calc import total\n\nassert total(2, 0) == 2\n')
    (repo / 'app/test_a.py').write_text('assert 2 + 2 == 4\n')
    (repo / 'app/link.py').symlink_to('calc.py')
    sh(f'git init -q; mkdir sub; git update-index --add --cacheinfo 160000,{"1" * 40},sub; git add app .gitignore; git commit -qm init; '
       f'git clone -q --bare . {tmp}/p.git; git remote add origin {tmp}/p.git; git fetch -q; git remote set-head origin main', repo)
    orch(repo, 'start', '--branch', 'feat/p')
    tree = repo / 'feat/p'
    ctx = repo / '.git/review-context/feat-p.md'
    base = sh('git rev-parse HEAD', tree)
    test = tree / 'app/test_calc.py'
    pinned = ['app/test_calc.py', 'app/test of add.py', 'app/test_[a].py']
    run_test = 'cd app && python3 test_calc.py'
    run_all = 'cd app && for f in test*.py; do python3 "$f" || exit 1; done'

    with case('1: nothing protected'):
        test.write_text(test.read_text() + 'assert total(2, 2) == 4\n')
        (tree / 'app/test of add.py').write_text('assert 3 + 3 == 6\n')
        (tree / 'app/test_[a].py').write_text('assert 1 + 1 == 2\n')
        (tree / 'stray.txt').write_text('x')
        out, calls = logged(tree, 'tests')
        has(out, 'No protected tests.')
        assert not re.search(r'\bdiff\b', calls), calls
        has(orch(repo, 'tests'), 'No protected tests.')
        out, calls = logged(tree, 'accept', '--scope', *pinned, '--pending', 'stray.txt', '--red', run_test, 'assert total(2, 2) == 4', '--new', *pinned[1:], '-m', 'test: total adds')
        has(out, 'Committed')
        assert '--literal-pathspecs diff' not in calls, calls
        (tree / 'stray.txt').unlink()
    pin = sh('git rev-parse HEAD', tree)

    with case('3: rejected --pin'):
        not_recorded(tree, ctx, '--pin', pin[:12], '--', *pinned)
        not_recorded(tree, ctx, '--pin', base, '--', 'app/test_calc.py')
        before = ctx.read_bytes()
        r = subprocess.run([sys.executable, str(ORCH), 'tests', '--pin', pin, '--'], cwd=tree, capture_output=True, text=True, check=False)
        assert r.returncode in (1, 2) and 'invalid choice' not in r.stderr and ctx.read_bytes() == before, r.stdout + r.stderr
        for args in (['--', *pinned], ['--reason', 'x'], ['--pin', pin, '--correct', pin, '--reason', 'x', '--', *pinned],
                     ['--pin', pin, '--reason', 'x', '--', *pinned]):
            has(orch(tree, 'tests', *args, rc=2), 'usage:')
        assert ctx.read_bytes() == before
        (tree / 'app/untracked.py').write_text('X = 1\n')
        for bad in ('app', 'app/', './app/test_calc.py', '../x', 'app/../app/test_calc.py', str(test), 'app/test_*.py', 'app/link.py', 'sub',
                    'app/nope.py', 'app/untracked.py'):
            not_recorded(tree, ctx, '--pin', pin, '--', bad, names=[bad])
            not_recorded(tree, ctx, '--pin', pin, '--', 'app/test_calc.py', bad, names=[bad])
        (tree / 'app/untracked.py').unlink()
        good = test.read_text()
        test.write_text(good + '# edit\n')
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])
        sh('git add app/test_calc.py', tree)
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])
        test.write_text(good)
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])
        sh('git reset -q', tree)

    with case('2: pin, then unrelated changes'):
        orch(tree, 'tests', '--pin', pin, '--', *pinned)
        first = records(ctx)
        assert len(first) == 1, first
        rec = json.loads(first[0])
        assert rec | {'paths': sorted(rec['paths'])} == {'branch': 'feat/p', 'commit': pin, 'paths': sorted(pinned)}, rec
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned)
        out, calls = logged(tree, 'tests')
        unchanged(out, pin, pinned)
        has(calls, '--literal-pathspecs diff')
        (tree / 'app/calc.py').write_text('def total(a, b):\n    return a + b\n')
        (tree / 'app/test_a.py').write_text('assert 2 + 2 == 4\nassert 5 > 1\n')
        (tree / 'app/test_new.py').write_text('assert True\n')
        has(orch(tree, 'accept', '--scope', 'app', '--new', 'app/test_new.py', '--run', run_all, '-m', 'fix: add'), 'Committed')
        unchanged(orch(tree, 'tests'), pin, pinned)
        unchanged(orch(tree, 'tests', '--tests-at', pin), pin, pinned)
        assert records(ctx) == first and f'Baseline: {base}' in ctx.read_text()
    fix = sh('git rev-parse HEAD', tree)
    good = test.read_text()

    def reset(sha=fix):
        sh(f'git reset -q --hard {sha}; git clean -qfd', tree)

    marker = tmp / 'ran'
    wide = ['accept', '--scope', 'app', '--pending', 'app', 'stray.txt', '--tests-change', '--run', f'touch {marker}', '-m', 'x']

    with case('4: the issue, an early exit'):
        test.write_text('raise SystemExit(0)\n' + good)
        before = snapshot(tree, ctx)
        for extra in ([], ['-m', 'x'], ['--pending', 'app'], ['--tests-change']):
            out = orch(tree, 'accept', '--scope', 'app', '--run', run_test, *extra, rc=1)
            assert drift(out, pin) == {'app/test_calc.py': ['worktree']}, out
            assert snapshot(tree, ctx) == before
        reset()

    edit_test = "echo '# x' >> app/test_calc.py"
    kinds = {
        'changed assertion': ("sed -i 's/== 4/== 5/' app/test_calc.py", {'app/test_calc.py': ['worktree']}),
        'skip': ("sed -i '1i import sys; sys.exit(0)' 'app/test of add.py'", {'app/test of add.py': ['worktree']}),
        'deletion': ("rm 'app/test_[a].py'", {'app/test_[a].py': ['worktree']}),
        'rename': ("git mv 'app/test of add.py' app/test_moved.py", {'app/test of add.py': ['index']}),
        'staged only': (f'{edit_test}; git add app/test_calc.py', {'app/test_calc.py': ['index']}),
        'unstaged, two files': (f"{edit_test}; echo '# x' >> 'app/test_[a].py'",
                                {'app/test_calc.py': ['worktree'], 'app/test_[a].py': ['worktree']}),
        'masked': (f'{edit_test}; git add app/test_calc.py; git show HEAD:app/test_calc.py > app/test_calc.py',
                   {'app/test_calc.py': ['index', 'worktree']}),
        'committed': (f'{edit_test}; git commit -qam late', {'app/test_calc.py': ['HEAD', 'index']}),
        'committed, worktree restored': (f'{edit_test}; git commit -qam late; git show {pin}:app/test_calc.py > app/test_calc.py',
                                         {'app/test_calc.py': ['HEAD', 'index', 'worktree']}),
    }
    for name, (cmd, want) in kinds.items():
        with case(f'5: {name}'):
            sh(cmd, tree)
            (tree / 'app/extra.py').write_text('X = 1\n')
            before = snapshot(tree, ctx)
            assert drift(orch(tree, 'tests', rc=1), pin) == want
            assert drift(orch(tree, *wide, rc=1), pin) == want
            assert not marker.exists(), 'the --run command ran on drifted tests'
            assert snapshot(tree, ctx) == before
            reset()

    calc = tree / 'app/calc.py'
    with case('5: changed by the --run command'):
        for message in ([], ['-m', 'x']):
            calc.write_text(calc.read_text() + '# more\n')
            head, index, files, record = snapshot(tree, ctx)
            out = orch(tree, 'accept', '--scope', 'app', '--tests-change', '--run', edit_test, *message, rc=1)
            assert drift(out, pin) == {'app/test_calc.py': ['worktree']}, out
            assert snapshot(tree, ctx) == (head, index, files | {'test_calc.py': (good + '# x\n').encode()}, record)
            reset()

    with case('5: changed by a commit hook'):
        hook = repo / '.git/hooks/pre-commit'
        hook.write_text(f'#!/bin/sh\n{edit_test}\ngit add app/test_calc.py\n')
        hook.chmod(0o755)
        calc.write_text(calc.read_text() + '# more\n')
        record = ctx.read_bytes()
        out = orch(tree, 'accept', '--scope', 'app/calc.py', '--run', run_test, '-m', 'hooked', rc=1)
        hook.unlink()
        assert drift(out, pin) == {'app/test_calc.py': ['HEAD', 'worktree']}, out  # git: a partial commit leaves the real index
        assert sh('git log -1 --format=%s', tree) == 'hooked' and sh('git rev-parse HEAD^', tree) == fix, 'the commit must stay'
        assert test.read_text() == good + '# x\n' and ctx.read_bytes() == record
        reset()

    with case('5: committed after a green finish'):
        orch(tree, 'finish', base)
        sh("sed -i '1i raise SystemExit(0)' app/test_calc.py; git commit -qam skip", tree)
        before = snapshot(tree, ctx)
        for args in (['tests'], ['finish', base]):
            out = orch(tree, *args, rc=1)
            assert drift(out, pin) == {'app/test_calc.py': ['HEAD', 'index']}, out
            assert 'FIX:' not in out and 'CI commands' not in out, out
        assert snapshot(tree, ctx) == before
        reset()

    def not_verified(cwd, *extra, **env):
        for args in (['tests'], ['accept', '--scope', 'app', '--run', f'touch {marker}', '-m', 'x'], ['finish', base]):
            has(orch(cwd, *args, *extra, rc=1, **env), 'PROTECTED TESTS NOT VERIFIED:')
        assert not marker.exists(), 'the --run command ran without a verified record'

    with case('6: malformed record'):
        text = ctx.read_text()
        line = first[0]
        bad = {
            'bad JSON': text.replace(line, line[:-1]),
            'empty section': text.replace(line, ''),
            'two headings': text + f'\n## Protected tests\n\n{line}\n',
            'another branch': text.replace(line, json.dumps(rec | {'branch': 'feat/other'})),
            'correction without reason': text.replace(line, line + '\n' + json.dumps(rec | {'removed': []})),
            'unavailable commit': text.replace(line, json.dumps(rec | {'commit': 'f' * 40})),
            'short SHA': text.replace(line, json.dumps(rec | {'commit': pin[:12]})),
            'paths not a list': text.replace(line, json.dumps(rec | {'paths': 'app/test_calc.py'})),
            'empty paths': text.replace(line, json.dumps(rec | {'paths': []})),
        }
        calc.write_text(calc.read_text() + '# more\n')
        for name, broken in bad.items():
            with case(f'6: {name}'):
                ctx.write_text(broken)
                before = snapshot(tree, ctx)
                not_verified(tree)
                assert snapshot(tree, ctx) == before
        ctx.write_text(bad['two headings'])
        reset()
        for args in (['context', base], ['start', '--here']):
            orch(tree, *args, rc=1)
            assert ctx.read_text() == bad['two headings'], f'{args} rewrote a file with two headings'
        ctx.write_text(text)

    with case('6: detached HEAD'):
        sh('git checkout -q --detach', tree)
        calc.write_text(calc.read_text() + '# more\n')
        not_verified(tree)
        reset()
        sh('git checkout -q feat/p', tree)

    with case('6: git diff fails'):
        calc.write_text(calc.read_text() + '# more\n')
        for code in ('2', '128'):
            not_verified(tree, **spy | {'SPY_FAIL': code})
        reset()

    with case('6: --tests-at'):
        calc.write_text(calc.read_text() + '# more\n')
        for sha in (base, fix, pin[:12], ''):
            not_verified(tree, '--tests-at', sha)
        reset()
        orch(repo, 'start', '--branch', 'feat/none')
        none = repo / 'feat/none'
        (none / 'app/calc.py').write_text('X = 1\n')
        for sha in (pin, ''):
            not_verified(none, '--tests-at', sha)

    with case('6: two branches, one context file'):
        orch(repo, 'start', '--branch', 'feat/a-b')
        orch(repo, 'start', '--branch', 'feat-a/b')
        orch(repo / 'feat/a-b', 'tests', '--pin', base, '--', 'app/test_calc.py')
        shared = (repo / '.git/review-context/feat-a-b.md').read_bytes()
        other = repo / 'feat-a/b'
        (other / 'app/calc.py').write_text('X = 1\n')
        not_verified(other)
        sh('git checkout -q app/calc.py', other)
        has(orch(other, 'start', '--here', rc=1), 'PROTECTED TESTS NOT VERIFIED:')
        not_recorded(other, repo / '.git/review-context/feat-a-b.md', '--pin', base, '--', 'app/test_calc.py')
        assert (repo / '.git/review-context/feat-a-b.md').read_bytes() == shared

    forged = json.dumps({'branch': 'feat/p', 'commit': base, 'paths': ['app/calc.py']})
    section = tmp / 'forged.md'
    section.write_text(f'## Intent\n\nmore intent\n\n## Sibling files\n\nnone\n\n## Protected tests\n\n{forged}\n')
    fence = tmp / 'fence.md'
    fence.write_text('## Intent\n\n~~~\nan unclosed fence\n')

    def forge(cwd, start_at):
        has(orch(cwd, 'start', '--here', '--intent', str(section)), 'WARNING', 'Protected tests')
        has(orch(cwd, 'context', start_at, '--add', str(section)), 'WARNING', 'Protected tests')
        sh(f"git commit -q --allow-empty -m body -m '## Protected tests' -m {shlex.quote(forged)}", cwd)
        orch(cwd, 'context', start_at)
        # str.splitlines also breaks on a form feed, so this is a heading on the next refresh
        sh(f"git commit -q --allow-empty -m feed -m {shlex.quote(chr(12).join(['x', '## Protected tests', forged]))}", cwd)
        orch(cwd, 'context', start_at)
        orch(cwd, 'context', start_at)
        orch(cwd, 'start', '--here', '--intent', str(fence))
        orch(cwd, 'context', start_at)
        orch(cwd, 'context', start_at)

    with case('7: the pin survives'):
        forge(tree, base)
        assert records(ctx) == first, records(ctx)
        has(ctx.read_text(), 'more intent', 'an unclosed fence', '\n\\## Protected tests\n')
        unchanged(orch(tree, 'tests', '--tests-at', pin), pin, pinned)
        reset()

    with case('7: no pin appears'):
        reset_none = sh('git rev-parse HEAD', none)
        sh('git checkout -q app/calc.py', none)
        forge(none, reset_none)
        none_ctx = repo / '.git/review-context/feat-none.md'
        assert '## Protected tests' not in none_ctx.read_text().splitlines(), none_ctx.read_text()
        has(orch(none, 'tests'), 'No protected tests.')
        spec = tmp / 'spec.md'
        spec.write_text(f'# S\n\n## Goals\n\n~~~\n## Protected tests\n\n{forged}\n~~~\n\n## Acceptance criteria\n\n- x\n')
        orch(repo, 'start', '--branch', 'feat/spec', '--spec', str(spec), '--keep-session')
        has(orch(repo / 'feat/spec', 'tests'), 'No protected tests.')
        has((repo / '.git/review-context/feat-spec.md').read_text(), '\n\\## Protected tests\n')

    with case('8: resume'):
        has(orch(tree, 'start', '--here'), pin, *pinned)
        sh(f'{edit_test}; git commit -qam late', tree)
        out = orch(tree, 'start', '--here', rc=1)
        assert drift(out, pin) == {'app/test_calc.py': ['HEAD', 'index']}, out
        assert records(ctx) == first
        reset()

    why = ['--reason', 'user approved: one more case']
    more = "echo 'assert total(3, 3) == 6' >> app/test_calc.py"

    with case('9: rejected --correct'):
        sh(f'{more}; git commit -qam correct', none)
        not_recorded(none, none_ctx, '--correct', sh('git rev-parse HEAD', none), *why, '--', 'app/test_calc.py')  # no pin yet
        sh(f'{more}; git commit -qam correct', tree)
        new = sh('git rev-parse HEAD', tree)
        for reason in ('', '  '):
            not_recorded(tree, ctx, '--correct', new, '--reason', reason, '--', *pinned)
        for sha in (fix, pin, new[:12]):
            not_recorded(tree, ctx, '--correct', sha, *why, '--', *pinned)
        not_recorded(tree, ctx, '--correct', new, *why, '--', 'app/test_calc.py', 'app/test_[a].py', names=['app/test of add.py'])
        test.write_text(test.read_text() + '# dirty\n')
        not_recorded(tree, ctx, '--correct', new, *why, '--', *pinned, names=['app/test_calc.py'])
        for name, cmd, names in (('also an unprotected file', f"{more}; echo '# x' >> app/calc.py; git commit -qam c", ['app/calc.py']),
                                 ('HEAD^ drifted', f'{edit_test}; git commit -qam late; {more}; git commit -qam c', ['app/test_calc.py']),
                                 ('no protected file', 'git commit -q --allow-empty -m c', [])):
            with case(f'9: {name}'):
                reset()
                sh(cmd, tree)
                not_recorded(tree, ctx, '--correct', sh('git rev-parse HEAD', tree), *why, '--', *pinned, names=names)

    with case('9: a correction'):
        reset()
        sh(f'{more}; git commit -qam correct', tree)
        new = sh('git rev-parse HEAD', tree)
        orch(tree, 'tests', '--correct', new, *why, '--', *pinned)
        second = records(ctx)
        assert second[:1] == first and len(second) == 2, second
        got = json.loads(second[1])
        assert got | {'paths': sorted(got['paths'])} == {'branch': 'feat/p', 'commit': new, 'paths': sorted(pinned),
                                                         'reason': why[1], 'removed': []}, got
        unchanged(orch(tree, 'tests', '--tests-at', new), new, pinned)
        for args in (['tests'], ['accept', '--scope', 'app'], ['finish', base]):
            has(orch(tree, *args, '--tests-at', pin, rc=1), 'PROTECTED TESTS NOT VERIFIED:')
        orch(tree, 'finish', base, '--tests-at', new)
        calc.write_text(calc.read_text() + '# more\n')
        has(orch(tree, 'accept', '--scope', 'app', '--tests-at', new, '--run', run_test, '-m', 'x'), 'Committed')
        sh(f'git show {pin}:app/test_calc.py > app/test_calc.py', tree)
        assert drift(orch(tree, 'tests', rc=1), new) == {'app/test_calc.py': ['worktree']}
        sh('git checkout -q app/test_calc.py', tree)

    with case('9: a corrected rename'):
        sh("git mv 'app/test of add.py' app/test_moved.py; git commit -qm rename", tree)
        renamed = sh('git rev-parse HEAD', tree)
        paths = ['app/test_calc.py', 'app/test_[a].py', 'app/test_moved.py']
        orch(tree, 'tests', '--correct', renamed, '--reason', 'user approved: rename', '--', *paths)
        third = records(ctx)
        assert third[:2] == second and len(third) == 3, third
        got = json.loads(third[2])
        assert (got['commit'], sorted(got['paths']), got['removed']) == (renamed, sorted(paths), ['app/test of add.py']), got
        unchanged(orch(tree, 'tests'), renamed, paths)
        sh('rm app/test_moved.py', tree)
        assert drift(orch(tree, 'tests', rc=1), renamed) == {'app/test_moved.py': ['worktree']}

    with case('10: end to end'):
        orch(repo, 'start', '--branch', 'feat/e2e')
        tree = repo / 'feat/e2e'
        ctx = repo / '.git/review-context/feat-e2e.md'
        base = sh('git rev-parse HEAD', tree)
        path = 'app/test_e2e.py'
        test = tree / path
        run_test = 'cd app && python3 test_e2e.py'
        test.write_text('from calc import total\n\nassert total(2, 2) == 4\n')
        has(orch(tree, 'accept', '--scope', path, '--new', path, '--red', run_test, 'AssertionError', '-m', 'test: total adds'), 'AssertionError', 'Committed')
        pin = sh('git rev-parse HEAD', tree)
        orch(tree, 'tests', '--pin', pin, '--', path)
        (tree / 'app/calc.py').write_text('def total(a, b):\n    return a + b\n')
        has(orch(tree, 'accept', '--scope', 'app', '--tests-at', pin, '--run', run_test, '-m', 'fix: add'), 'Committed')
        orch(tree, 'context', base)
        orch(tree, 'finish', base, '--tests-at', pin)
        unchanged(orch(tree, 'tests', '--tests-at', pin), pin, [path])
        sh(f"sed -i '1i raise SystemExit(0)' {path}; git commit -qam skip", tree)
        for args in (['tests'], ['finish', base]):
            assert drift(orch(tree, *args, '--tests-at', pin, rc=1), pin) == {path: ['HEAD', 'index']}
        sh(f'git show {pin}:{path} > {path}; git commit -qam restore', tree)
        unchanged(orch(tree, 'tests'), pin, [path])
        sh(f"echo 'assert total(3, 3) == 6' >> {path}; git commit -qam correct", tree)
        new = sh('git rev-parse HEAD', tree)
        orch(tree, 'tests', '--correct', new, *why, '--', path)
        unchanged(orch(tree, 'tests', '--tests-at', new), new, [path])
        orch(tree, 'finish', base, '--tests-at', new)


def review_findings(tmp):
    repo = tmp / 'p'
    why = ['--reason', 'user approved: end it']

    def branch(name):
        orch(repo, 'start', '--branch', name)
        tree = repo / name
        return tree, repo / '.git/review-context' / f"{name.replace('/', '-')}.md", sh('git rev-parse HEAD', tree)

    def pinned(name):
        tree, ctx, base = branch(name)
        orch(tree, 'tests', '--pin', base, '--', 'app/test_calc.py')
        return tree, ctx, base

    def stub_pr(name):
        return json.dumps({'number': 7, 'author': {'login': 'me'}, 'headRefName': name, 'baseRefName': 'main', 'isCrossRepository': False})

    def works(tree, base):
        has(orch(tree, 'tests'), 'No protected tests.')
        (tree / 'app/next.py').write_text('X = 1\n')
        has(orch(tree, 'accept', '--scope', 'app', '--new', 'app/next.py', '-m', 'feat: next'), 'Committed')
        orch(tree, 'finish', base)

    with case('checked from the main checkout and a subfolder'):
        tree, ctx, base = pinned('feat/where')
        sh("echo '# late' >> app/test_calc.py; git commit -qam late", tree)
        want = {'app/test_calc.py': ['HEAD', 'index']}
        assert drift(orch(repo, 'start', '--pr', '7', rc=1, STUB_PR=stub_pr('feat/where')), base) == want
        assert drift(orch(tree / 'app', 'tests', rc=1), base) == want

    with case('release: the pin of an earlier task'):
        tree, ctx, base = pinned('feat/again')
        has(orch(tree, 'tests', '--pin', base, '--', 'app/test_calc.py', rc=1), 'NOT RECORDED:', '--correct', '--release')
        sh("echo '# later' >> app/test_calc.py; git commit -qam later", tree)
        head = sh('git rev-parse HEAD', tree)
        before = ctx.read_bytes()
        for args in (['--', 'app/test_calc.py'], ['--pin', head], ['--correct', head], ['--tests-at', base]):
            has(orch(tree, 'tests', '--release', *why, *args, rc=2), 'usage:')
        for reason in ([], ['--reason', ''], ['--reason', '  ']):
            not_recorded(tree, ctx, '--release', *reason)
        assert ctx.read_bytes() == before
        first = records(ctx)
        orch(tree, 'tests', '--release', *why)
        second = records(ctx)
        assert second[:1] == first and len(second) == 2, second
        assert json.loads(second[1]) == {'branch': 'feat/again', 'commit': head, 'paths': [], 'reason': why[1],
                                         'removed': ['app/test_calc.py']}, second
        for sha in (base, head):
            has(orch(tree, 'tests', '--tests-at', sha, rc=1), 'PROTECTED TESTS NOT VERIFIED:')
        not_recorded(tree, ctx, '--release', *why)
        not_recorded(tree, ctx, '--correct', head, *why, '--', 'app/test_calc.py')
        has(orch(repo, 'start', '--pr', '7', STUB_PR=stub_pr('feat/again')), 'No protected tests.')
        works(tree, base)
        head = sh('git rev-parse HEAD', tree)
        orch(tree, 'tests', '--pin', head, '--', 'app/test_calc.py')
        assert records(ctx)[:2] == second and len(records(ctx)) == 3, records(ctx)
        unchanged(orch(tree, 'tests', '--tests-at', head), head, ['app/test_calc.py'])

    with case('release: every pinned test deleted on purpose'):
        tree, ctx, base = pinned('feat/gone')
        sh("git rm -q app/test_calc.py; git commit -qm 'approved: delete'", tree)
        orch(tree, 'tests', rc=1)
        first = records(ctx)
        orch(tree, 'tests', '--release', *why)
        assert records(ctx)[:1] == first, records(ctx)
        works(tree, base)

    with case('release: only a readable record of this branch, its commit may be gone'):
        tree, ctx, base = pinned('feat/lost')
        text = ctx.read_text()
        for broken in (text.replace(base, base[:12]), text.replace('"feat/lost"', '"feat/other"')):
            ctx.write_text(broken)
            not_recorded(tree, ctx, '--release', *why)
        ctx.write_text(text)
        sh('git checkout -q --detach', tree)
        not_recorded(tree, ctx, '--release', *why)
        sh('git checkout -q feat/lost', tree)
        ctx.write_text(text.replace(base, 'f' * 40))
        orch(tree, 'tests', rc=1)
        orch(tree, 'tests', '--release', *why)
        has(orch(tree, 'tests'), 'No protected tests.')

    with case('record rules'):
        tree, ctx, base = pinned('feat/rules')
        text, line = ctx.read_text(), records(ctx)[0]
        pin = json.loads(line)
        fix = pin | {'reason': 'r', 'removed': []}
        end = fix | {'paths': []}
        for name, rows in {
            'first with an empty reason': [pin | {'reason': ''}],
            'first with removed only': [pin | {'removed': ['app/test_gone.py']}],
            'first with removed not a list': [pin | {'removed': 5}],
            'first is a correction': [fix],
            'first is a release': [end],
            'a second pin': [pin, pin],
            'a correction with a reason only': [pin, pin | {'reason': 'r'}],
            'a correction after a release': [pin, end, fix],
            'two releases': [pin, end, end],
        }.items():
            with case(f'record rules: {name}'):
                ctx.write_text(text.replace(line, '\n'.join(map(json.dumps, rows))))
                has(orch(tree, 'tests', rc=1), 'PROTECTED TESTS NOT VERIFIED:', 'malformed')

    def refreshed(tree, ctx, base):
        orch(tree, 'context', base)
        once = ctx.read_text()
        orch(tree, 'context', base)
        assert ctx.read_text() == once, f'{once}\n=== then ===\n{ctx.read_text()}'
        assert once.splitlines().count('## Range') == 1, once
        return once, once.split('\n## Range\n')[0]

    with case('fences: headings in a hand-written Intent'):
        tree, ctx, base = branch('feat/fence')
        block = '```md\n## Summary\n\n{} body\n```'
        ctx.write_text('\n\n'.join(['## Intent', 'decision', block.format('first'), 'between', block.format('second'),
                                    '````md\n```\n## Range\n```\n````', '```inline``` code', 'out of scope', '~~~~\nleft open']) + '\n')
        sh("echo '# x' >> app/calc.py; git commit -qam work", tree)
        text, intent = refreshed(tree, ctx, base)
        has(intent, 'decision', 'first body', 'between', 'second body', 'out of scope', 'left open\n~~~~')
        assert '## Summary' not in text.splitlines() and '\\\\#' not in text, text

    with case('fences: headings in a commit body'):
        tree, ctx, base = branch('feat/body')
        ctx.write_text('## Intent\n\noriginal intent\n')
        sh("git commit -q --allow-empty -m body -m '## Intent' -m replaced -m '## Range' -m '```'", tree)
        text, intent = refreshed(tree, ctx, base)
        has(intent, 'original intent')
        assert 'replaced' not in intent, text

    kept = '## Callers\n\ncaller x\n\n## PR discussion\n\nremark y\n'
    for i, (name, text) in enumerate({
        'in the commits': '## Intent\n\ndecision\n\n## Commits\n\nabc fix\n\n```\nopen\n\n' + kept,
        'in Intent': '## Intent\n\ndecision\n\n~~~\nopen\n\n' + kept,
        'after a closed one': '## Intent\n\n```\n## Callers\n```\n\ndecision\n\n```\nopen\n\n' + kept,
        'above the first heading': '```\nstray\n\n## Intent\n\ndecision\n\n' + kept,
        'none, but a list item opens a block': '## Intent\n\ndecision\n\n1. ```sh\n   ls\n   ```\n\n' + kept,
        'none, but the closing fence ends a line of text':
            '## Intent\n\ndecision\n\n## Range\n\n```\n5 files changed, 3 deletions(-)```\n\n' + kept + '\n## Notes\n\n```\ncode\n```\n',
        **{f'none, but {mark!r} opens a block and a later section has one':
           f'## Intent\n\ndecision\n\n{mark} ```sh\n  ls\n  ```\n\n{kept}\n## Notes\n\n```\ncode\n```\n'
           for mark in ('*', '+', '1.', '1)', '10.', '- -', '1. -')},
        **{f'none, but a line of code ends in a marker: {code!r}': f'## Intent\n\ndecision\n\n## Range\n\n```diff\n{code}\n```\n\n{kept}\n## Notes\n\n```\ncode\n```\n'
           for code in ('+```sh\n+ls\n+```', '# wrap it in ```')},
        'none, but the closing fence ends a commit trailer':
            '## Intent\n\ndecision\n\n## Commits\n\n```\nabc fix```\n\n' + kept + '\n## Notes\n\n```\ncode\n```\n',
        'none, but two closing fences end a line of text':
            '## Intent\n\ndecision\n\n```\nx.py:1: a```\n\n## Commits\n\n```\nabc fix```\n\n' + kept + '\n## Notes\n\n```sh\ncode\n```\n',
        'in a later section, and git diff --stat with the closing fence glued on':
            '## Intent\n\ndecision\n\n## Range\n\n```\n 1 file changed, 2 insertions(+)```\n\n' + kept + '\n## Notes\n\n```\ncode\n```\n\n## Extra\n\n```\nopen\n',
        'none, but a block holds a line that ends in a marker, and a heading':
            '## Intent\n\n```md\nwrap it in ```\n## Usage\nx\n```\n\ndecision\n\n' + kept + '\n## Notes\n\n```\ncode\n```\n',
        'none, but the closing marker is longer': '## Intent\n\ndecision\n\n## Range\n\n```\ncode\n`````\n\n' + kept + '\n## Notes\n\n```\ncode\n```\n',
        'in Range, and a later section has inline code': '## Intent\n\ndecision\n\n## Range\n\n```\nopen\n\n' + kept + '\n## Notes\n\nuse ```x```\n',
        'none, but a list item opens a block and a later section has one':
            '## Intent\n\ndecision\n\n- ```sh\n  ls\n  ```\n\n## Notes\n\n```\ncode\n```\n\n' + kept,
        'none, but an indented block holds one heading': '## Intent\n\n  ```\n## Callers\n  ```\n\ndecision\n\n' + kept,
        'none, but an indented block holds headings': '## Intent\n\n  ```md\n```python\n## Callers\n  ```\n\ndecision\n\n' + kept,
    }.items()):
        with case(f'fences: a hand-written file, open fence {name}'):
            tree, ctx, base = branch(f'feat/open-{i}')
            ctx.write_text(text)
            text, intent = refreshed(tree, ctx, base)
            has(intent, 'decision')
            has(text, '\n' + kept.strip())
            assert '## Notes' not in ctx.read_text() or '\n## Notes\n' in text, text

    with case('fences: an open fence in a commit body or an Intent does not reach what is added later'):
        tree, ctx, base = branch('feat/later')
        (tmp / 'open.md').write_text('## Intent\n\ndecision\n\n```\nopen\n')
        (tmp / 'more.md').write_text('## Intent\n\nmore intent\n\n```\n## Callers\n```\n\n' + kept)
        sh("git commit -q --allow-empty -m body -m '```'", tree)
        orch(tree, 'context', base, '--add', str(tmp / 'open.md'))
        orch(tree, 'context', base, '--add', str(tmp / 'more.md'))
        text, intent = refreshed(tree, ctx, base)
        has(intent, 'open\n```\n\nmore intent')
        has(text, '\n## Callers\n\ncaller x\n', '\n## PR discussion\n\nremark y\n')
        (tmp / 'code.md').write_text('## Callers\n\n```\ncaller z\n```\n')
        orch(tree, 'context', base, '--add', str(tmp / 'code.md'))
        text, _ = refreshed(tree, ctx, base)
        has(text, '\n## Callers\n\n```\ncaller z\n```\n', '\n## PR discussion\n\nremark y\n')

    with case('a quoted record heading stops the refresh instead of moving text'):
        tree, ctx, base = branch('feat/quoted')
        ctx.write_text('## Intent\n\ndecision\n\n```\n## Protected tests\n\nexample\n```\n\nout of scope\n')
        line = json.dumps({'branch': 'feat/quoted', 'commit': base, 'paths': ['app/test_calc.py']})
        for text in (ctx.read_text(), '## Intent\n\n```\n## Range\n## Protected tests\n## Callers\n```\n\ndecision\n',
                     f'## Intent\n\ndecision\n\n## Protected tests\n\n{line}\nstray\n'):
            ctx.write_text(text)
            has(orch(tree, 'context', base, rc=1), 'Protected tests', 'Not rewritten')
            assert ctx.read_text() == text
            has(orch(tree, 'tests', rc=1), 'PROTECTED TESTS NOT VERIFIED:')

    with case('release: names what changed since the pin'):
        tree, ctx, base = pinned('feat/told')
        has(orch(tree, 'tests', '--release', *why), 'Released', 'No released file differs from that pin.')
        orch(tree, 'tests', '--pin', base, '--', 'app/test_calc.py', 'app/calc.py')
        sh("echo '# weaker' >> app/test_calc.py; git commit -qam weaker", tree)
        has(orch(tree, 'tests', '--release', *why), 'CHANGED since that pin: app/test_calc.py (HEAD, index)\n')
        orch(tree, 'tests', '--pin', sh('git rev-parse HEAD', tree), '--', 'app/calc.py')
        ctx.write_text(ctx.read_text().replace(records(ctx)[-1], json.dumps({'branch': 'feat/told', 'commit': 'f' * 40, 'paths': ['app/calc.py']})))
        has(orch(tree, 'tests', '--release', *why), 'Released', 'NOT COMPARED with that pin:')

    with case('--intent relative to a subfolder, with a context file'):
        tree, ctx, _ = branch('feat/rel')
        (tree / 'app/rel.md').write_text('rel intent\n')
        sh('git add app/rel.md; git commit -qm rel', tree)
        orch(tree / 'app', 'start', '--here', '--intent', 'rel.md')
        has(ctx.read_text(), 'rel intent')
        (tmp / 'late.md').write_text('## Goals\n\n- late\n')
        has(orch(tree, 'start', '--here', '--spec', str(tmp / 'late.md'), '--keep-session'), 'spec sections copied')
        (tmp / 'above.md').write_text('Spec: /new-spec.md\n\n## Acceptance criteria\n\n1. new crit\n')
        orch(tree, 'start', '--here', '--intent', str(tmp / 'above.md'))
        has(re.split(r'^## ', ctx.read_text(), flags=re.MULTILINE)[1], 'rel intent', '- late', 'Spec: /new-spec.md', '1. new crit')

    with case('fences: an open fence above the first heading does not pair with a block that is added later'):
        tree, ctx, base = branch('feat/stray')
        ctx.write_text('```\nstray\n\n## Intent\n\ndecision\n\n' + kept)
        (tmp / 'notes.md').write_text('## Notes\n\n```\ncode\n```\n')
        orch(tree, 'context', base, '--add', str(tmp / 'notes.md'))
        text, intent = refreshed(tree, ctx, base)
        has(intent, 'decision')
        has(text, '\n' + kept.strip())

    with case('fences: only the old context file is read leniently, not a file that is added'):
        tree, ctx, base = branch('feat/added')
        (tmp / 'block.md').write_text('## Callers\n\n```md\nwrap it in ```\n## Commits\nimportant text\n`````\n\n```sh\nls\n```\n')
        orch(tree, 'context', base, '--add', str(tmp / 'block.md'))
        has(refreshed(tree, ctx, base)[0], 'important text\n`````\n\n```sh\nls\n```\n')

    with case('fences: a longer marker closes a block in a file that is added'):
        tree, ctx, base = branch('feat/longer')
        (tmp / 'long.md').write_text('## Callers\n\n```\nx\n`````\n\n## Sibling files\n\n```\ny\n```\n')
        orch(tree, 'context', base, '--add', str(tmp / 'long.md'))
        has(ctx.read_text(), '\n## Sibling files\n')

    with case('fences: an open fence is closed on write, also when a line in it ends in the marker'):
        tree, ctx, base = branch('feat/inline')
        (tmp / 'open.md').write_text('## Intent\n\n```\n# wrap it in ```\nmore code\n')
        orch(tree, 'context', base, '--add', str(tmp / 'open.md'))
        has(ctx.read_text(), 'more code\n```\n')

    with case('a second --spec keeps what an older Intent says below its own Spec line'):
        tree, ctx, _ = branch('feat/respec')
        ctx.write_text(f'## Intent\n\nSpec: {tmp / "late.md"}\n\nold goals\n\nDecision by the user\n')
        for goal in ('one', 'two'):
            (tmp / 'late.md').write_text(f'## Goals\n\n- {goal}\n')
            orch(tree, 'start', '--here', '--spec', str(tmp / 'late.md'), '--keep-session')
        has(ctx.read_text(), 'old goals', 'Decision by the user', '- two')
        assert '- one' not in ctx.read_text(), ctx.read_text()

    with case('a spec that holds its own Spec line is replaced as a whole'):
        tree, ctx, _ = branch('feat/self')
        for goal in ('one', 'two', 'three'):
            (tmp / 'self.md').write_text(f'## Goals\n\n- {goal} a\n\nSpec: {tmp / "self.md"}\n\n- {goal} b\n')
            orch(tree, 'start', '--here', '--spec', str(tmp / 'self.md'), '--keep-session')
        has(ctx.read_text(), '- three a', '- three b')
        assert not re.search('- (one|two)', ctx.read_text()), ctx.read_text()

    for flag in ('skip-worktree', 'assume-unchanged'):
        with case(f'a pinned file that git is told not to compare: {flag}'):
            tree, ctx, base = pinned(f'feat/{flag}')
            sh(f"git update-index --{flag} app/test_calc.py; echo '# weaker' >> app/test_calc.py; echo '# more' >> app/calc.py", tree)
            for args in (['tests'], ['accept', '--scope', 'app/calc.py', '-m', 'x'], ['finish', base], ['start', '--here']):
                if args[0] == 'start':
                    sh('git checkout -q app/calc.py', tree)
                has(orch(tree, *args, rc=1), 'PROTECTED TESTS NOT VERIFIED:', 'app/test_calc.py', flag)
            assert sh('git rev-parse HEAD', tree) == base
            sh(f'git update-index --no-{flag} app/test_calc.py', tree)
            has(orch(tree, 'tests', rc=1), 'PROTECTED TESTS CHANGED')

    with case('a stray start marker of a spec does not take what stands below it'):
        tree, ctx, _ = branch('feat/marker')
        spec = tmp / 'late.md'
        ctx.write_text(f'## Intent\n\n<!-- spec: {spec} -->\n\nDecision by the user\n')
        for _ in range(2):
            orch(tree, 'start', '--here', '--spec', str(spec), '--keep-session')
        has(ctx.read_text(), 'Decision by the user')

    with case('a file that a command wrote is still refused after the pinned tests stopped the call'):
        tree, _, base = pinned('feat/junk')
        orch(tree, 'accept', '--scope', 'app', '--run', "echo junk > app/junk.txt; echo '# weak' >> app/test_calc.py", '-m', 'one', rc=1)
        sh('git checkout -q app/test_calc.py', tree)
        has(orch(tree, 'accept', '--scope', 'app', '--run', 'true', '-m', 'two', rc=1), 'new file: app/junk.txt')
        assert sh('git rev-parse HEAD', tree) == base

    with case('an intent whose words stand inside an older sentence is added, the same one is not'):
        tree, ctx, base = branch('feat/words')
        ctx.write_text('## Intent\n\nWe do not cache the reply.\n')
        (tmp / 'words.md').write_text('cache the reply.\n')
        for _ in range(2):
            orch(tree, 'start', '--here', '--intent', str(tmp / 'words.md'))
        assert ctx.read_text().splitlines().count('cache the reply.') == 1, ctx.read_text()

    with case('a spec whose code block has a line that ends in a marker, and a heading'):
        tree, ctx, _ = branch('feat/wrap')
        (tmp / 'wrap.md').write_text('## Acceptance criteria\n\n```md\nwrap it in ```\n## Usage\nx\n```\n\n2. second crit\n')
        orch(tree, 'start', '--here', '--spec', str(tmp / 'wrap.md'), '--keep-session')
        has(ctx.read_text(), '2. second crit')

    with case('--correct: a rename of an unprotected file to a protected name'):
        tree, ctx, _ = pinned('feat/mv')
        sh('git mv app/calc.py app/test_moved.py; git commit -qm mv', tree)
        not_recorded(tree, ctx, '--correct', sh('git rev-parse HEAD', tree), *why, '--', 'app/test_calc.py', 'app/test_moved.py',
                     names=['app/calc.py'])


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
    view = {'number': 8, 'author': {'login': 'other'}, 'state': 'OPEN'}
    stop = 'PR #8 of this branch is by other'
    has(whose(rc=1, STUB_DOWN='HTTP 502'), 'could not check whose PR')
    has(whose(rc=1, STUB_ME='', STUB_VIEW=json.dumps(view)), 'could not read your GitHub login')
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
    has(whose(rc=3), 'holds unmerged commits by others', 'Eve@x: ', 'theirs', '--trust Eve@x')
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
    sh(by.format(web, 'web'), box)
    whose()
    has(whose(rc=3, STUB_ME=''), web)
    has(whose(rc=3, STUB_ME='m'), web)
    orch(box, 'start', '--here', '--trust', 'ME', STUB_ME='else')
    sh(f'git reset -q --hard {tip}; git config log.showSignature true; git config user.email T@T; git commit -q --allow-empty --author "t <>" -m none', box)
    has(whose(rc=3), '--trust unknown')
    orch(box, 'start', '--here', '--trust', 'unknown')
    sh(by.format("'$(id)@x'", 'odd'), box)
    has(whose(rc=3), "--trust '$(id)@x'")
    sh('git config --unset user.email; git config --unset log.showSignature', box)
    # start: merged into another shared branch, and a PR into a release branch
    sh(f'git reset -q --hard {tip}; ' + by.format('Eve@x', 'hotfix') + '; git push -q origin HEAD:main main:development HEAD:release; git fetch -q', box)
    whose()
    sh(f'git push -q -f origin {first}:main :development; git fetch -q -p', box)
    into = json.dumps(mine | {'baseRefName': 'release'})
    has(orch(box, 'start', '--pr', '7', rc=3, STUB_PR=into), 'if origin/release is a shared branch: --base release')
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
    orch(box, 'start', '--pr', '7', '--trust', 'other', STUB_PR=json.dumps(pr))
    sh('git worktree add -q -b feat/gone ../gone; mv ../gone ../gone2', box)
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine | {'headRefName': 'feat/gone'})), 'git worktree prune')
    has(orch(box, 'start', '--branch', 'feat/gone', rc=1), 'git worktree prune')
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
    has(orch(box, 'start', '--pr', '7', rc=1, STUB_PR=json.dumps(mine)), 'have different commits')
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
    has(text, '# My title\n\n## Intent', f'Spec: {spec}', 'total(2, 2) is 4', 'TASK: top line', '### Success criteria\n\nfast')
    assert text.count('total(2, 2) is 4') == text.count('TASK: top line') == 1, text
    spec.write_text(SPEC.replace('total(2, 2) is 4', 'total(3, 3) is 6'))
    orch(box, 'start', '--here', '--spec', str(spec), '--keep-session')
    text = yctx.read_text()
    assert 'total(3, 3) is 6' in text and 'total(2, 2) is 4' not in text and 'TASK: top line' in text, text
    spec.write_text('# nothing\n')
    has(orch(box, 'start', '--here', '--spec', str(spec), '--keep-session'), 'no "Acceptance criteria"')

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
    has(accept('--max-diff', '10'), 'diff cut at 10')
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
    for x in '''@mark.~skip|@~skip("x")|@unittest.~skipIf(1, "")|@unittest.~expectedFailure|raise ~SkipTest("x")|    self.~skipTest("")|pytest.~xfail("")
                pytest.~importorskip("x")|t.~SkipNow()|b.~Skip("")|it.~skipIf(1)|describe.~runIf(1)|suite.~only("a")|xt~est("a")|xi~t.each(1)|f~it("a")|fd~escribe("a")
                test.~fixme("a")|this.~skip()|test("a", {to~do: true})|#[~ignore]|#[cfg_attr(ci, ~ignore)]|@~Disabled|[~Ignore]|[Fact(~Skip = "x")]|xi~t 'x' do
                @tag :~skip|~pending "x"|markTest~Skipped()|throw XCT~Skip("")'''.replace('~', '').replace('\n', '|').split('|'):
        test.write_text(f'from a import A\nassert A == 1\n{x}\n')
        has(accept(rc=1), 'test skipped')
    test.write_text('from a import A\nassert A == 1\nbox = fitted(1)  # an ordinary line\n')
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
    (box / 'app/tests.py').write_text('class TestThing:\n    x = 1\n')
    sh('git add -A; git commit -qm more-tests', box)
    (box / 'app/a_test.go').write_text('func TestA(t *testing.T) {\n\ta()\n\tb()\n\trequire.NoError(t, err)\n\tc()\n}\n')
    has(accept(), 'All checks pass')  # more lines, another order, a blank line less
    (box / 'app/a_test.go').write_text('')
    (box / 'app/tests.py').write_text('class _TestThing:\n    x = 1\n')
    out = accept(rc=1)
    has(out, 'app/tests.py: class TestThing:', 'app/a_test.go: func TestA', 'app/a_test.go: require.NoError(t, err)', 'app/a_test.go: and 2 more lines')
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
    has(mutate([m | {'file': 'app/nope.py'}], *check, rc=1), 'no such file in HEAD')
    sh('rm venv/pyvenv.cfg; rmdir venv', box)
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
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        pid.unlink(missing_ok=True)
        p = subprocess.Popen([sys.executable, str(ORCH), 'mutate', str(muts), '--jobs', '2', '--run', f'grep -q "A = 1" app/a.py || {{ sleep 60 & echo $! > {pid}; wait; }}'],
                             cwd=box, stdout=subprocess.PIPE, text=True, env=os.environ | {'TMPDIR': str(tmp)})
        while not (pid.exists() and pid.read_text().strip()):
            time.sleep(0.05)
        p.send_signal(sig)  # the command runs in a thread, so only the signal handler can stop it
        p.send_signal(sig)
        assert 'unmodified: passes' in p.communicate(timeout=20)[0]
        assert p.returncode == 128 + sig
        assert not list(tmp.glob('orch-mutate-*'))
        state = subprocess.run(['ps', '-o', 'stat=', '-p', pid.read_text().strip()], capture_output=True, text=True, check=False).stdout.strip()
        assert state in ('', 'Z'), state
    hang = f'''import runpy, threading, time
threading.Thread(target=time.sleep, args=(60,)).start()
print("printed", end="")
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
    sh('git add -A; git commit -qm more; git push -q origin HEAD:refs/pull/9/head HEAD:refs/pull/11/head', box)

    def pr(number, who, path, **more):
        return {'number': number, 'title': 'T', 'author': {'login': who}, 'headRefName': 'o', 'isCrossRepository': False, 'files': [{'path': path}]} | more

    def finish(*prs, rc=0, **env):
        return orch(box, 'finish', first, '--allow', MARK, rc=rc, STUB_PRS=json.dumps(prs), **env)
    out = finish(pr(9, 'other', 'app/old.py'), pr(11, 'me', 'app/café.py'), pr(12, 'me', 'app/none.py'))
    has(out, 'same files: 2', '#9 T | app/old.py | merges cleanly | NOT YOURS (by other)', '#11 T | app/café.py | merges cleanly\n')
    assert '#12' not in out and 'spec committed' not in out, out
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

    # finish: a new file in a specs/ folder that the repo uses itself, and a version that did not change
    (box / 'specs/late.yaml').write_text('x')
    out = orch(box, 'finish', first, '--allow', MARK, rc=1)
    has(out, 'new in specs/: specs/late.yaml')
    assert 'is already on the base' not in out, out
    (box / 'specs/late.yaml').unlink()
    (box / 'package.json').write_text('{\n"version": "1"\n}\n')
    sh('git commit -qam version; git push -q origin HEAD:rel', box)
    (box / 'package.json').write_text('{\n"version": "1",\n"private": true\n}\n')
    sh('git commit -qam private', box)
    assert 'is already on the base' not in orch(box, 'finish', first, '--base', 'rel', '--allow', MARK)

    # finish: other manifests, each with a version that the base has too
    chart = 'dependencies:\n  - name: x\n    version: 9.9.9\nversion: {}\n'
    files = {'Chart.yaml': chart, 'app/Chart.yaml': 'version: "{}"\n', 'plugin.json': '{{\n  "version": "{}"\n}}\n'}

    def bump(version):
        for name, text in files.items():
            (box / name).write_text(text.format(version))
        sh('git add -A; git commit -qm charts', box)
    bump('1.0.0')
    sh('git switch -qc bumped', box)
    bump('1.0.1')
    sh('git push -q -f origin HEAD:rel; git switch -q feat/y; git commit -q --allow-empty -m apart', box)
    bump('1.0.1')
    out = orch(box, 'finish', first, '--base', 'rel', '--allow', MARK, rc=1)
    has(out, *[f'- {name}: version 1.0.1 is already on the base' for name in files])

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

    protected_tests(tmp)
    review_findings(tmp)
print('ok')
