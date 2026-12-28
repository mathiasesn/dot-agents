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
import shlex
import shutil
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


@contextlib.contextmanager
def case(name):
    """Name the case in a failure."""
    try:
        yield
    except AssertionError as e:
        e.add_note(f'case {name}')
        raise


def drift(out, pin):
    """{path: [where]} of a drift report against pin."""
    assert f'PROTECTED TESTS CHANGED since {pin}' in out.splitlines(), out
    rows = re.findall(r'^- (.+) \(([^()]*)\)$', out, re.MULTILINE)
    assert len(rows) == len(dict(rows)), out
    return {path: [w.strip() for w in where.split(',')] for path, where in rows}


def unchanged(out, pin, paths):
    head = f'Protected tests unchanged since {pin}: '
    has(next((x for x in out.splitlines() if x.startswith(head)), head + '(no such line)\n' + out), *paths)


def records(ctx):
    """The lines of the one Protected tests section, whatever code fences are around it."""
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
    """orch tests, and its checks in accept, finish, start and context."""
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'  # an edit of the same size in the same second keeps a stale .pyc
    # a git that logs its arguments, and fails the guard's diff with the exit code in SPY_FAIL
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
    (repo / 'app/test_a.py').write_text('assert 2 + 2 == 4\n')  # the decoy that app/test_[a].py matches as a glob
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
        has(orch(repo, 'tests'), 'No protected tests.')  # no context file at all
        out, calls = logged(tree, 'accept', '--scope', *pinned, '--pending', 'stray.txt', '--red', run_test, '-m', 'test: total adds')
        has(out, 'Committed')
        assert '--literal-pathspecs diff' not in calls, calls
        (tree / 'stray.txt').unlink()
    pin = sh('git rev-parse HEAD', tree)

    with case('3: rejected --pin'):
        not_recorded(tree, ctx, '--pin', pin[:12], '--', *pinned)
        not_recorded(tree, ctx, '--pin', base, '--', 'app/test_calc.py')
        before = ctx.read_bytes()
        r = subprocess.run([sys.executable, str(ORCH), 'tests', '--pin', pin, '--'], cwd=tree, capture_output=True, text=True, check=False)
        # no paths may be argparse's syntax error (2) or a rejected argument (1)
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
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])  # unstaged
        sh('git add app/test_calc.py', tree)
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])  # staged
        test.write_text(good)
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned, names=['app/test_calc.py'])  # staged, the worktree restored
        sh('git reset -q', tree)

    with case('2: pin, then unrelated changes'):
        orch(tree, 'tests', '--pin', pin, '--', *pinned)
        first = records(ctx)
        assert len(first) == 1, first
        rec = json.loads(first[0])
        assert rec | {'paths': sorted(rec['paths'])} == {'branch': 'feat/p', 'commit': pin, 'paths': sorted(pinned)}, rec
        not_recorded(tree, ctx, '--pin', pin, '--', *pinned)  # a second pin
        out, calls = logged(tree, 'tests')
        unchanged(out, pin, pinned)
        has(calls, '--literal-pathspecs diff')  # the spy sees the guard
        (tree / 'app/calc.py').write_text('def total(a, b):\n    return a + b\n')
        (tree / 'app/test_a.py').write_text('assert 2 + 2 == 4\nassert 5 > 1\n')
        (tree / 'app/test_new.py').write_text('assert True\n')
        has(orch(tree, 'accept', '--scope', 'app', '--run', run_all, '-m', 'fix: add'), 'Committed')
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
            (tree / 'app/extra.py').write_text('X = 1\n')  # in scope and untracked: the index shows if accept got to work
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
        assert drift(out, pin) == {'app/test_calc.py': ['HEAD', 'worktree']}, out  # a partial commit leaves the real index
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

    # inputs that try to set or replace the record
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
        has(orch(tree, 'accept', '--scope', path, '--red', run_test, '-m', 'test: total adds'), 'AssertionError', 'Committed')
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
    """The release of a pin, the record rules, code fences in the context file, and where the commands run."""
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
        has(orch(tree, 'accept', '--scope', 'app', '-m', 'feat: next'), 'Committed')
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
        not_recorded(tree, ctx, '--release', *why)  # nothing left to release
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
        """The context file after two refreshes, which must agree, and its Intent."""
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
        orch(tree, 'context', base, '--add', str(tmp / 'code.md'))  # its fence must not pair with the one of the commit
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
        has(orch(tree, 'start', '--here', '--spec', str(tmp / 'late.md'), '--keep-session'), 'WARNING: --spec was not copied')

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
    protected_tests(tmp)
    review_findings(tmp)
print('ok')
