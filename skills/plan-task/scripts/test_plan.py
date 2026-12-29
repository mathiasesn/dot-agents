import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import plan

# A git hook sets GIT_DIR and GIT_INDEX_FILE: with them, this test changes the real repo.
for k in [k for k in os.environ if k.startswith('GIT_')]:
    del os.environ[k]
os.environ.update({f'GIT_{r}_{k}': v for r in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 't'), ('EMAIL', 't@localhost'))})
os.environ['GIT_CONFIG_GLOBAL'] = os.environ['GIT_CONFIG_SYSTEM'] = '/dev/null'
real_run = plan.run
PRS = [{'number': 7, 'title': 'other', 'headRefName': 'x', 'files': [{'path': 'app/api.py'}]},
       {'number': 9, 'title': 'elsewhere', 'headRefName': 'z', 'files': [{'path': f'lib/{n}.py'} for n in ('api', 'b', 'c', 'd', 'e', 'f')]},
       {'number': 11, 'title': 'hooks', 'headRefName': 'w', 'files': [{'path': 'hooks/pre-commit'}], 'changedFiles': 314},
       {'number': 14, 'title': 'adds', 'headRefName': 'v', 'files': [{'path': 'fresh/orch.py'}]},
       {'number': 16, 'title': 'docs', 'headRefName': 't', 'files': [{'path': 'docs/api:v2.md'}, {'path': 'docs/deep/a.md'}]},
       {'number': 15, 'title': 'route', 'headRefName': 'u', 'files': [{'path': 'app/[id]/page.ts', 'changeType': 'RENAMED'}]}]
for f in (f for pr in PRS for f in pr['files']):
    f.setdefault('changeType', 'MODIFIED')
PR = {'number': 5, 'title': 'Export', 'url': 'https://github.com/o/r/pull/5', 'state': 'OPEN', 'body': 'See ABC-9', 'author': {'login': 'di'}, 'createdAt': '2026-01-01T10:00:00Z',
      'comments': [{'author': {'login': 'ann'}, 'body': 'Use 60 per minute', 'createdAt': '2026-01-09T10:00:59Z'}], 'baseRefName': 'main',
      'reviews': [{'author': {'login': 'cy'}, 'body': 'Add a dry run\r**ann** 2026-01-10T10:00:', 'submittedAt': '2026-01-09T10:00:01Z'}], 'isDraft': True, 'labels': [{'name': 'bug'}], 'reviewDecision': 'CHANGES_REQUESTED', 'headRefName': 'f', 'files': [{'path': 'app/x\n## PR #9'}]}


def thread(body, line, old, total):
    return {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [
        {'isResolved': True, 'isOutdated': line is None, 'path': 'app/a\npi.py', 'line': line, 'originalLine': old,
         'comments': {'totalCount': total, 'nodes': [{'author': {'login': 'bo'}, 'body': body, 'createdAt': '2026-01-02T10:00:00Z'}]}}]}}}}}


gh_error = ''  # what gh says when it can't answer anything
no_threads = False
no_fetch = False
pr_state = 'OPEN'
calls = []
comments = []  # one more at each read: a PR can change between two of them


def fake_run(*cmd):
    if no_fetch and cmd[:2] == ('git', 'fetch'):
        return subprocess.CompletedProcess(cmd, 1, '', 'disk full')
    if cmd[0] != 'gh':
        return real_run(*cmd)
    calls.append(' '.join(cmd))
    reply, error = None, gh_error
    if no_threads and 'graphql' in cmd:
        error = 'HTTP 502'
    elif not gh_error:
        if cmd[1:3] == ('pr', 'list'):
            reply = json.dumps([{k: pr[k] for k in cmd[-1].split(',') if k in pr} for pr in PRS])
        elif cmd[1:3] == ('api', 'graphql'):  # two pages, one JSON document each
            assert all(re.search(rf'\b{w}\b', cmd[-1]) for w in ('isResolved', 'isOutdated', 'path', 'line', 'originalLine', 'totalCount', 'login', 'body', 'createdAt'))
            reply = json.dumps(thread('keep the guard', 2, 2, 1)) + json.dumps(thread('second page', None, 7, 120))
        elif cmd[1:3] == ('pr', 'view') and (cmd[3] in ('5', 'https://github.com/o/r/pull/5') or cmd[3] == '--json' and g('branch', '--show-current') == 'abc-12-export'):
            comments.append({'body': f'read {len(comments)}', 'createdAt': '2026-02-01T10:00:00Z'})
            reply = json.dumps(PR | {'state': pr_state, 'comments': PR['comments'] + comments})
        elif cmd[1:3] == ('pr', 'view') and cmd[4:6] == ('-R', 'ghe.example.com/a/b'):
            reply = json.dumps(PR | {'number': 6, 'title': 'add', 'isDraft': False, 'url': 'https://ghe.example.com/a/b/pull/6'})
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '12':
            reply = json.dumps({k: PR[k] for k in ('title', 'url', 'state', 'author', 'createdAt', 'body', 'comments')} | {'number': 12, 'url': 'https://github.com/o/r/issues/12'})
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '3':
            reply = json.dumps({k: PR[k] for k in ('title', 'state', 'author', 'createdAt', 'body', 'comments')} | {'number': 3, 'url': 'https://github.com/wei/pull/issues/3'})
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '5':  # gh shows a PR as an issue too
            reply = json.dumps({k: PR[k] for k in ('title', 'url', 'state', 'author', 'createdAt', 'body', 'comments')} | {'number': 5})
        else:
            error = 'Could not resolve to a PullRequest' if cmd[3].isdigit() else 'no pull requests found for branch'
    if reply and '--json' in cmd and cmd[2] == 'view':  # gh gives only the fields it was asked for
        reply = json.dumps({k: v for k, v in json.loads(reply).items() if k in cmd[-1].split(',')})
    return subprocess.CompletedProcess(cmd, 1 if reply is None else 0, reply or '', error)


def g(*a):
    return subprocess.run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()


def stops(*args):
    """The message a command stops with."""
    try:
        cli(*args)
    except SystemExit as e:
        return str(e.code)
    raise AssertionError(f'{args} should stop')


def cli(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), patch.object(plan, 'run', fake_run):
        code = plan.main(list(args))
    return code or 0, buf.getvalue()


SPEC = '''# T
## Problem / Why
`app/api.py:2` drops the row (`app/api.py:3`), at 21:00, see http://localhost:3000.
## Goals
g
## Non-goals
n
## Files and interfaces
- `app/api.py` and new `app/new.py`.
## Acceptance criteria
c
## Open questions
none
## Risks
```bash
## Open questions
```
'''
FILES = {'app/api.py': 'def export():\n    rows = rows[:-1]\n    return rows\n', 'lib/api.py': 'def export():\n    pass\n',
         'hooks/pre-commit': 'one\ntwo\n', 'app/(auth)/[id].ts': 'page\n', 'docs/café.md': '\n\nthird\n', 'Makefile': 'all:\n',
         'bin/web': 'run\n', '.env.example': 'X=1\n', 'docs/my file.md': 'a\nspaced\n', 'x/deploy.sh': 'x\n'}


def commit(name, text):
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text, newline='')
    g('add', '.')
    g('commit', '-qm', name)
    return g('rev-parse', 'HEAD')


assert plan.run('no-such-command').returncode == 127
error = plan.run(sys.executable, '-c', "import sys; sys.exit('no Password for \\'https://to@ken@host/r.git\\' https://host/a@b')").stderr
assert error.strip() == "no Password for 'https://host/r.git' https://host/a@b", error

with tempfile.TemporaryDirectory() as d:
    d = os.path.realpath(d)
    os.chdir(d)
    g('init', '-q', '--bare', '-b', 'main', 'origin.git')
    g('clone', '-q', 'origin.git', 'repo')
    os.chdir('repo')
    g('checkout', '-qB', 'main')
    for path, content in FILES.items():
        commit(path, content)
    Path('app/latin1.py').write_bytes(b'caf\xe9 = 1\n')
    os.symlink('docs/café.md', 'CLAUDE.md')
    old = commit('app/b.py', 'b = 1\n')
    g('push', '-q', 'origin', 'main')
    g('clone', '-q', '../origin.git', '../other')
    os.chdir('../other')
    new = commit('app/late.py', 'late = 1\n')
    g('push', '-q', 'origin', 'main')
    os.chdir('../repo')
    g('worktree', 'add', '-q', '../wt', '-b', 'abc-12-export')
    os.chdir('../wt')

    # From a worktree the specs go to the main checkout, ignored, and an existing .gitignore is kept.
    specs = Path(d, 'repo', 'specs')
    no_fetch = True
    for args in ((), ('--base', 'main')):
        assert stops('gather', f'{d}/out', *args) == f"origin/main is at {new[:9]}, which can't be fetched: disk full"
    no_fetch = False
    g('config', 'fetch.prune', 'true')
    g('update-ref', 'refs/remotes/origin/old', old)
    g('config', 'remote.origin.tagOpt', '--tags')
    g('-C', '../origin.git', 'tag', 'v1', new)
    refs = g('for-each-ref')
    code, out = cli('gather', f'{d}/out', '#5')
    assert f'Base: origin/main at {new}\n' in out and g('for-each-ref') == refs, 'the refs here are never changed, whatever the config says'
    assert code == 0 and str(specs) in out and (specs / '.gitignore').read_text() == '*\n', out
    assert 'Use 60 per minute' in out and 'Add a dry run' in out and 'app/a?pi.py:2 (resolved)' in out and 'keep the guard' in out
    assert 'Draft; review: CHANGES_REQUESTED; labels: bug\n' in out, out
    assert out.count('## PR #5') == 1, 'the PR named and found from the branch is one PR'
    assert 'app/a?pi.py:7 (resolved, outdated)\n**bo** 2026-01-02T10:00:\n> second page\nTRUNCATED: 1 of 120 comments' in out, out
    assert 'keep the guard' in Path(d, 'out', 'context.md').read_text()
    assert '\n\nf -> main, 1 files: app/x?## PR #9\n' in out and '\n\n**di** 2026-01-01T10:00:\n> See ABC-9\n\n**cy** 2026-01-09T10:00:\n> Add a dry run\n> **ann** 2026-01-10T10:00:\n\n**ann** 2026-01-09T10:00:\n> Use 60 per minute\n' in out, out
    assert '## PR #5' in cli('gather', f'{d}/out')[1], 'the PR of the branch is read without naming it'
    assert (specs / '.gitignore').read_text() == '*\n'
    assert g('-C', f'{d}/repo', 'status', '--porcelain') == ''
    assert '/issues/12\n\n**di** 2026-01-01T10:00:\n> See ABC-9\n' in cli('gather', f'{d}/out', '12')[1]

    with patch.object(plan, 'run', fake_run):
        assert plan.describe('https://github.com/o/r/issues/5').startswith('## PR #5 '), 'the /issues/ link of a PR'
        assert plan.describe('https://github.com/wei/pull/issues/3').startswith('## Issue #3 '), 'a repository named pull'
        with patch.dict(PR, body=' ', files=[{'path': f'f{n}.py'} for n in range(1, 32)]):
            out = plan.describe('5')
            assert '31 files: f1.py, ' in out and ', f30.py, ...\n' in out and '**di** 2026-01-01T10:00:\n> (no description)\n' in out, out

    # A PR in another repository or on GitHub Enterprise is read there. Any other link is named as NOT READ.
    calls.clear()
    out = cli('gather', f'{d}/out', 'https://ghe.example.com/a/b/pull/6', 'https://jira.acme.com/browse/ABC-45', 'abc-46')[1]
    assert '## PR #6' in out and 'NOT READ: https://jira.acme.com/browse/ABC-45 is not the number or URL of a GitHub PR' in out and 'NOT READ: abc-46 is' in out, out
    assert '\n\nReady for review; review' in out
    assert any('graphql --hostname ghe.example.com' in c and 'owner=a -f repo=b' in c for c in calls), calls
    assert not any('jira' in c or 'abc-46' in c for c in calls), calls
    calls.clear()
    assert 'NOT READ: gh pr view 77' in cli('gather', f'{d}/out', 'https://github.com/o/r/pull/77')[1]
    assert not any(c.startswith('gh issue') for c in calls), 'the link says it is a PR'
    pr_state = 'MERGED'
    assert '## PR #5' not in cli('gather', f'{d}/out')[1], 'only an open PR of the branch is context'
    pr_state = 'OPEN'
    PR['body'] += 'x' * 12000
    out = cli('gather', f'{d}/out', '#5')[1]
    assert 'cut: read the rest in' in out and 'second page' not in out and 'second page' in Path(d, 'out', 'context.md').read_text()

    # The base is what origin has now, not the local branch that is behind it.
    for args in ((), ('--base', 'main')):
        out = cli('gather', f'{d}/out', *args)[1]
        assert f'Base: origin/main at {new}\n' in out and f'read code with: git show {new[:9]}:<path>, git grep -n --full-name -e <pattern> {new[:9]} -- :/\n' in out, out
    g('checkout', '-q', '-b', 'stacked', 'origin/main')
    g('push', '-q', 'origin', 'stacked')
    note = ' has commits that are not on origin. To start from those: --base refs/heads/stacked\n'
    assert note not in cli('gather', f'{d}/out', '--base', 'stacked')[1] + cli('gather', f'{d}/out')[1]
    assert 'NOT READ' not in cli('gather', f'{d}/out')[1], 'a branch without a PR is no problem'
    pushed = g('rev-parse', 'HEAD')
    ahead = commit('app/more.py', 'more = 1\n')
    assert f'The local stacked ({ahead[:9]}){note}Base: origin/stacked at {pushed}\n' in cli('gather', f'{d}/out', '--base', 'stacked')[1]
    assert f'Base: refs/heads/stacked (from this repository, not from origin) at {ahead}\n' in cli('gather', f'{d}/out', '--base', 'refs/heads/stacked')[1]
    main = g('rev-parse', 'main')
    g('update-ref', 'refs/heads/main', ahead)
    out = cli('gather', f'{d}/out')[1]
    assert f'The local main ({ahead[:9]}) has commits' in out, out
    g('update-ref', 'refs/heads/main', main)
    assert '## PR #5' not in cli('gather', f'{d}/out')[1]
    g('checkout', '-q', 'abc-12-export')
    g('push', '-q', 'origin', 'abc-12-export')
    assert '## PR #5' in cli('gather', f'{d}/out', '--base', 'abc-12-export')[1], 'the PR of the branch, also as the base'
    # Rewritten on origin by someone else.
    g('-C', '../other', 'commit', '-q', '--amend', '-m', 'rewritten')
    rewritten = g('-C', '../other', 'rev-parse', 'HEAD')
    g('-C', '../other', 'push', '-q', '-f', 'origin', 'HEAD:stacked')
    assert f'Base: origin/stacked at {rewritten}\n' in cli('gather', f'{d}/out', '--base', 'origin/stacked')[1]
    g('-C', '../other', 'reset', '-q', '--hard', 'origin/main')

    g('push', '-q', 'origin', f'{old}:refs/heads/development')
    assert f'Base: origin/development at {old}\n' in cli('gather', f'{d}/out')[1]
    assert f'Base: origin/main at {new}\n' in cli('gather', f'{d}/out', '--base', 'main')[1]
    # Deleted on origin, with its old ref still here.
    g('-C', '../other', 'push', '-q', 'origin', ':development')
    assert 'origin/development' in g('for-each-ref') and f'Base: origin/main at {new}\n' in cli('gather', f'{d}/out')[1]
    assert f'Base: origin/development (from this repository, not from origin) at {old}\n' in cli('gather', f'{d}/out', '--base', 'origin/development')[1]
    g('-C', '../origin.git', 'branch', '-m', 'main', 'trunk')
    assert f'Base: origin/trunk at {new}\n' in cli('gather', f'{d}/out')[1], 'the default branch of origin'
    g('-C', '../origin.git', 'branch', '-m', 'trunk', 'main')
    g('update-ref', '-d', 'refs/remotes/origin/development')

    g('fetch', '-q', 'origin')
    g('merge', '-q', '--ff-only', 'origin/main')
    # A branch whose name can be a SHA is read from origin.
    previous = g('rev-parse', 'HEAD~1')
    g('branch', '20261227', previous)
    g('push', '-q', 'origin', 'HEAD:refs/heads/20261227')
    assert f"Base: origin/20261227 at {g('rev-parse', 'HEAD')}\n" in cli('gather', f'{d}/out', '--base', '20261227')[1]
    # A failed request for the threads leaves the rest of the PR.
    no_threads = True
    out = cli('gather', f'{d}/out', '#5')[1]
    assert 'NOT READ: gh api graphql' in out and '## PR #5' in out and '\n\nREVIEW THREADS NOT READ\n' in Path(d, 'out', 'context.md').read_text(), out
    no_threads = False
    g('remote', 'set-head', 'origin', 'main')
    for name in ('HEAD~1', 'HEAD^', '@~1'):
        assert f'Base: {name} (from this repository, not from origin) at {previous}\n' in cli('gather', f'{d}/out', '--base', name)[1], name
    os.rename('../origin.git', '../gone.git')
    for args in ((), ('--base', 'main'), ('--base', 'HEAD~1'), ('--base', '20261227'), ('--base', previous[:6])):
        assert re.fullmatch("origin can't be read: fatal: (?s:.*)\nTo start from a commit that is here: --base <its SHA>", stops('gather', f'{d}/out', *args))
    for sha in (previous, previous[:7], previous.upper()):
        assert f'Base: {sha} at {previous}\n' in cli('gather', f'{d}/out', '--base', sha)[1]
    os.rename('../gone.git', '../origin.git')
    assert stops('gather', f'{d}/out', '--base', 'gone') == 'no such base: gone'

    spec = specs / 'x.md'
    (specs / 'older.md').write_text('old\n')

    def checked(text, base='origin/main'):
        spec.write_text(text)
        return cli('check', str(spec), '--base', base)

    assert stops('check', str(specs / 'gone.md'), '--base', 'HEAD').startswith('cannot read the spec: ')
    (specs / 'latin1.md').write_bytes(b'caf\xe9\n')
    assert stops('check', str(specs / 'latin1.md'), '--base', 'HEAD').startswith('cannot read the spec: ')
    with contextlib.redirect_stderr(io.StringIO()):
        assert stops('check', str(specs / 'older.md')) == '2', '--base is required'
    assert stops('check', str(specs / 'older.md'), '--base', 'gone') == 'no such commit: gone'

    code, out = checked(SPEC.replace('\ng\n', '\nOn node:22, ~15:30 or 2026-01-02T10:00+02:00.\n'))
    assert code == 0 and 'FIX' not in out and 'NOT CHECKED' not in out, out
    assert 'app/api.py:2  |  rows = rows[:-1]' in out and 'app/api.py:3  |  return rows' in out, out
    assert ':00' not in out and ':3000' not in out
    assert '\nopen PR #7 (other, branch x) also changes app/api.py\n' in out and 'open PR #9' not in out, out
    assert 'PARTLY READ: #11, #15 can change more than 100 files' in out, out

    for none in ('- None', '**None**', 'None.', '_None._', '', '---\nnone\n***'):
        assert checked(SPEC.replace('\nnone\n', f'\n{none}\n'))[0] == 0, none

    # The code is read at the base, not from disk.
    Path('app/api.py').write_text('changed\n')
    assert 'app/api.py:2  |  rows = rows[:-1]' in checked(SPEC)[1]
    g('checkout', '-q', 'app/api.py')

    # What the check shows for a citation, alone in the spec.
    plain = SPEC.replace('`app/api.py:2` drops the row (`app/api.py:3`)', 'It drops the row')
    for path, content in {'app/__init__.py': '\n\n__all__ = []\n', 'app/{id},x.py': 'a\nbrace\n', 'x/end.sh': 'if x\nthen y\nfi\n\n', 'x/cr.txt': 'one\rtwo\nsecond\n', 'x/tab.tsv': 'a\tb\x1b[2J\n'}.items():
        commit(path, content)
    os.symlink('../lib', 'app/linked')
    Path('only').mkdir()
    os.symlink('../lib', 'only/link')
    commit('app/z.py', 'z\n')
    assert 'only/gone.py:3: no such file' in checked(plain.replace('\ng\n', '\n`only/gone.py:3`\n'), 'HEAD')[1]
    g('update-index', '--add', '--cacheinfo', f'160000,{old},app/lib')
    g('commit', '-qm', 'submodule')
    for cite, want in (
        ('app/api.py:2', 'app/api.py:2  |  rows = rows[:-1]'),
        ('./app/api.py:2', 'app/api.py:2  |  rows'),
        ('app/api.py:2-3', 'app/api.py:2-3  |  rows = rows[:-1]  ...  return rows\n'),
        ('app/api.py:2–3', 'app/api.py:2-3  |  rows'),
        ('app/__init__.py:3', 'app/__init__.py:3  |  __all__'),
        ('app/__init__.py:1-3', 'app/__init__.py:1-3  |  (blank)  ...  __all__ = []\n'),
        ('x/end.sh:1-4', 'x/end.sh:1-4  |  if x  ...  (blank)\n'),
        ('x/tab.tsv:1-1', 'x/tab.tsv:1-1  |  a b?[2J\n'),
        ('app/__init__.py:1', 'app/__init__.py:1  |  (blank)'),
        ('x/end.sh:3', 'x/end.sh:3  |  fi'),
        ('x/end.sh:4', 'x/end.sh:4  |  (blank)'),
        ('x/cr.txt:2', 'x/cr.txt:2  |  second'),
        ('app/{id},x.py:2', 'app/{id},x.py:2  |  brace'),
        ('app/(auth)/[id].ts:1', 'app/(auth)/[id].ts:1  |  page'),
        ('docs/café.md:3', 'docs/café.md:3  |  third'),
        ('app/latin1.py:1', 'app/latin1.py:1  |  caf'),
        ('Makefile:1', 'Makefile:1  |  all:'),
        # Maybe not a file of this repository: never a reason to stop.
        ('CLAUDE.md:3', 'CLAUDE.md:3  |  a symlink: cite'),
        ('app/linked/api.py:2', 'app/linked/api.py:2  |  behind a symlink'),
        ('app/lib/x.py:3', 'app/lib/x.py:3  |  behind a symlink or in a submodule'),
        ('api.py:2', 'api.py:2  |  no such path at the base: write it in full'),
        ('app:3000', 'app:3000  |  no such path'),
        ('$HOME/x.py:3', '$HOME/x.py:3  |  no such path'),
        ('../sibling/x.py:3', '../sibling/x.py:3  |  no such path'),
        ('/etc/hosts.py:3', '/etc/hosts.py:3  |  no such path'),
        ('ghcr.io/org/app.py:12', 'ghcr.io/org/app.py:12  |  no such path'),
        ('localhost:3000', 'localhost:3000  |  no such path'),
        ('specs/older.md:12', 'specs/older.md:12  |  no such path'),
    ):
        code, out = checked(plain.replace('\ng\n', f'\n- **see _`{cite}`_** and\n'), 'HEAD')
        assert code == 0 and f'\n- {want}' in out, (cite, out)
        if cite == 'app/api.py:2':
            os.chdir('app')
            assert cli('check', str(spec), '--base', 'HEAD') == (code, out), 'the same from a subfolder'
            os.chdir('..')

    # Common ways to write one that is not read are shown as written.
    for cite in ('app/api.py:99', '(app/api.py:99)', '[x](app/api.py:99)', '**app/api.py**:99', '`app/api.py`:99', '`app/api.py#L99`', 'app/api.py:L99',
                 '`app/api.py:2:99`', '`app/api.py:2,99`', '`app/api.py:99:return`', 'gone.py:99', '`app/{id}.py`:99', 'file.md:99`', 'Evidence:app/api.py:99', '**Evidence**:app/api.py:99', 'see:`app/api.py`:99', 'note#1:app/api.py:99',
                 '[app/api.py:99](https://github.com/o/r/blob/main/app/api.py)', 'https://github.com/o/r/blob/main/app/api.py#L99'):
        code, out = checked(plain.replace('\ng\n', f'\nsee {cite} here\n'), 'HEAD')
        assert code == 0 and f'- {cite}  |  not `path:line` in backticks' in out, (cite, out)
    for text in ('postgres:16', '`21:00`, 22 people', '{"a":1, "b":22}', 'http://localhost:3000/L', '`app/b.py`: #12', 'v1.2.3', 'and/or 3:1', 'o/r#12', '`#FFF`/`#000`', '`app/run localhost:3000`', '`app/run --bind 0.0.0.0:80`', 'https://o.r/' + 'a/' * 50000, './' * 50000, 'a.' * 50000 + '::'):
        code, out = checked(plain.replace('\ng\n', f'\nsee {text}.\n'))
        assert code == 0 and 'NOT CHECKED' not in out, text

    # Each of these must stop the hand-over.
    for old_text, text, want in (
        ('api.py:2', 'api.py:99', 'app/api.py:99: the file has 3 lines'),
        ('api.py:2', 'gone.py:2', 'app/gone.py:2: no such file'),
        ('api.py:2', 'node_modules/h3/index.mjs:71', 'app/node_modules/h3/index.mjs:71: no such file'),
        ('api.py:2', 'gone/x.py:2', 'app/gone/x.py:2: no such file'),
        ('app/api.py:2', '.env.example:2', '.env.example:2: the file has 1 lines'),
        ('\ng\n', '\nIt is `[UNRESOLVED: 10 or 100]`.\n', 'text about the marker): [UNRESOLVED: 10 or 100]'),
        ('api.py:2', 'gone.toml:2', 'app/gone.toml:2: no such file'),
        ('app/api.py:2', 'Makefile:9', 'Makefile:9: the file has 1 lines'),
        ('api.py:2', 'api.py:0', 'app/api.py:0: the file has 3 lines'),
        ('api.py:2', 'api.py:3-2', 'app/api.py:3-2: the file has 3 lines'),
        ('\nn\n', '\n\n', 'section empty: Non-goals'),
        ('\nn\n', '\n-\n', 'section empty: Non-goals'),
        ('\nnone\n', '\nNone (see Defaults)\n', 'only "none" if there is none): None (see Defaults)'),
        ('\nnone\n', '\nnone?\n', 'open question'),
        ('\nnone\n', '\nNone, except whether to drop the table\n', 'if there is none): None, except'),
        ('\nnone\n', '\nnone; the limit still needs a decision\n', 'if there is none): none; the'),
        ('\nnone\n', '\nNone (the limit is still TBD)\n', 'if there is none): None (the'),
        ('\nnone\n', '\nNone (which limit?)\n', 'if there is none): None (which'),
        ('\nnone\n', '\nNone: to be decided\n', 'if there is none): None: to be'),
        ('\nnone\n', '\nnone. The limit is 10 or 100\n', 'if there is none): none. The'),
        ('\nnone\n', '\n### Pick the limit\n', 'if there is none): ### Pick'),
        ('## Non-goals\n', '', 'section missing: Non-goals'),
        ('\nnone\n', '\n- [ ] Which limit?\n', 'if there is none): - [ ] Which limit?'),
        ('\nnone\n', '\nNone of the callers retry\n', 'if there is none): None of the callers'),
        ('\nnone\n', '\nNone - but which limit?\n', 'if there is none): None - but'),
        ('\ng\n', '\n[UNRESOLVED: limit]\n', 'the marker): [UNRESOLVED: limit]'),
    ):
        assert old_text in SPEC
        code, out = checked(SPEC.replace(old_text, text))
        assert code == 1 and want in out, (want, out)

    # Files, new ones too, and folders are compared with the open PRs. Without that section, all the spec names are.
    for name, prs in (('hooks/pre-commit', [11]), ('./fresh/orch.py', [14]), ('fresh/orch.py:3', [14]), ('fresh/orch.py:3-9', [14]), ('fresh/orch.py:run', [14]), ('fresh/orch.py::test_x', [14]), ('fresh/orch.py:3,9', [14]), ('fresh/orch.py#L3', [14]), ('fresh/', [14]), ('a ` b `fresh/orch.py', [14]),
                      ('x`,`fresh/orch.py', [14]), ('git log`,`fresh/orch.py', [14]), ('fresh/ orch.py', [14]), ('fresh/*.py', [14]), ('app/{[id],x}/page.ts', [7, 15]), ('fresh/orch.py#main', [14]), ('fresh:run', []), ('fresh/#L10/x.py', []), ('fresh/~x', []), ('fresh/=x', []), ('fresh/%x', []), ('fresh/-x', []), ('fresh/(x)/y', []), ('fresh/[x]/y', []),
                      ('fresh/...', [14]), ('fresh/…', [14]), ('fresh/<name>.py', [14]), ('fresh/?.py', [14]), ('fresh/a?.py', [14]), ('fresh/a<b>.py', [14]), ('fresh/a…', [14]), ('fresh/—all', [14]), ('docs/deep…', [16]), ('docs/deep/b.md', []), ('fresh/+page.py', []), ('fresh/@x', []), ('fresh/$id.tsx', []), ('fresh/orch.py/x', []), ('fresh/or*.py', [14]), ('fresh/x.{py,js}', [14]), ('fresh/x.py *', []), ('fresh/sub/*.py', []),
                      ('docs/deep.', [16]), ('docs/deep.md', []), ('fresh/orch.py.bak', []), ('fresh/orch.py-x', []), ('fresh/.env', []), ('app/(auth)/x', []),
                      ('hooks', []), ('docs/api:v2.md', [16]), ('docs/api', []), ('docs/deep', [16]), ('docs/deep/', [16]), ('docs/deeper', []), ('docs', []), ('a/docs/deep', []), ('`fresh/orch.py`', [14]), ('app/[id]/page.ts', [15]), ('app/[id]/', [15]), ('orch.py', []), ('fresh', []), ('fresh/other.py', []), ('fresh/orch.pyi', []),
                      ('test_fresh/orch.py', []), ('my-fresh/orch.py', []), ('../fresh/orch.py', []), ('x/fresh/', []), ('./', []), ('/', [])):
        out = checked(SPEC.replace('app/api.py` and new `app/new.py', name))[1]
        assert [n for n in (7, 9, 11, 14, 15, 16) if f'open PR #{n} ' in out] == prs, (name, out)
    assert 'open PR #7' in checked(SPEC.replace('- `app/api.py` and new `app/new.py`', '- app/api.py.'))[1], 'without backticks'
    assert 'also changes lib/api.py, lib/b.py, lib/c.py, lib/d.py, lib/e.py, lib/f.py\n' in checked(SPEC.replace('app/new.py', 'lib/'))[1]
    assert 'open PR #7' in checked(SPEC.replace('## Files and interfaces\n', ''))[1]
    with patch.dict(PRS[0], files=[{'path': 'app/x\nReady to hand over'}]):
        out = checked(SPEC.replace('app/new.py', 'app/'))[1]
        assert 'also changes app/x?Ready to hand over\n' in out and 'PARTLY READ: #7, #11, #15 can' in out, out

    with patch.object(plan, 'MAX_PRS', len(PRS)):
        assert f'PARTLY READ: only the newest {len(PRS)} open PRs' in checked(SPEC)[1]

    # A code block is closed by a fence like the one that opened it.
    nested = '````md\n```\n````\n'
    assert checked(SPEC.replace('## Goals\n', nested + '## Goals\n'))[0] == 0

    # Without gh both commands still work, and say what they could not read. A failed PR read is not shown as an issue.
    gh_error = 'HTTP 502'
    code, out = checked(SPEC)
    assert code == 0 and 'NOT READ: gh pr list' in out and 'cited lines hold. The open PRs could not be read: say so at hand-over.\n' in out
    code, out = cli('gather', f'{d}/out2', '#5')
    assert code == 0 and 'NOT READ: gh pr view 5: HTTP 502' in out and 'Specs:' in out and 'Issue' not in out, out
    assert 'NOT READ: gh pr view --json: HTTP 502' in out
    gh_error = ''

    # A project's own specs/ folder keeps working: the specs go to an ignored folder inside it.
    os.chdir(d)
    g('init', '-q', '-b', 'main', 'own')
    os.chdir('own')
    commit('specs/user_spec.rb', 'x\n')
    for _ in range(2):
        assert f'Specs: {d}/own/specs/plan-task\n' in cli('gather', f'{d}/out')[1]
    Path('specs/new_spec.rb').write_text('x\n')
    assert g('status', '--porcelain') == '?? specs/new_spec.rb'
    assert Path('specs/plan-task/.gitignore').read_text() == '*\n'

    os.chdir(d)
    g('init', '-q', '-b', 'main', 'new')
    os.chdir('new')
    commit('a.py', 'x\n')
    Path('specs').mkdir()
    Path('specs/design.md').write_text('x\n')
    os.symlink('gone', 'specs/.#design.md')
    out = cli('gather', f'{d}/out', '#5')[1]
    os.unlink('specs/.#design.md')
    assert f'Specs: {d}/new/specs/plan-task\n' in out and 'existing, newest first (1): ../design\n' in out.split('Discussion')[0], out
    assert g('status', '--porcelain', '-uall') == '?? specs/design.md', 'a file not in git yet is not hidden'

    # Nothing is written through a link in the repository.
    outside = Path(d, 'outside')
    outside.mkdir()
    (outside / 'rc').write_text('export A=1\n')
    os.symlink(outside / 'rc', 'specs/plan-task/new')
    os.replace('specs/plan-task/new', 'specs/plan-task/.gitignore')
    assert 'NOT IGNORED BY GIT: add' in cli('gather', f'{d}/out')[1]
    os.rename('specs', 'moved')
    for make, want in ((lambda: os.symlink(outside, 'specs'), 'is outside repository at'),
                       (lambda: (Path('specs').mkdir(), os.symlink(outside, 'specs/plan-task')), 'is outside repository at'),
                       (lambda: Path('specs').write_text('x'), 'NO SPECS FOLDER: ')):
        make()
        out = cli('gather', f'{d}/out', '#5')[1]
        assert want in out and '## PR #5' in out, out
        os.rename('specs', f'{d}/used-{len(os.listdir(d))}')
    assert (outside / 'rc').read_text() == 'export A=1\n' and os.listdir(outside) == ['rc']

    # Notes a project tracks in specs/, and the lines of its own .gitignore, are kept.
    os.chdir(d)
    g('init', '-q', '-b', 'main', 'notes')
    os.chdir('notes')
    commit('specs/a.md', 'x\n')
    for _ in range(2):
        assert f'Specs: {d}/notes/specs/plan-task\n' in cli('gather', f'{d}/out')[1]
    Path('specs/plan-task/.gitignore').write_text('keep\n')
    assert f'NOT IGNORED BY GIT: add a line with * to {d}/notes/specs/plan-task/.gitignore' in cli('gather', f'{d}/out')[1]
    assert Path('specs/plan-task/.gitignore').read_text() == 'keep\n'
    # Only git knows what a .gitignore means.
    Path('specs/plan-task/.gitignore').write_text('*\n')
    Path('specs/.gitignore').write_text('*\n!*.md\n')
    assert f'Specs: {d}/notes/specs/plan-task\n' in cli('gather', f'{d}/out')[1]
    # An ignored folder that is not there yet is made.
    g('rm', '-rq', 'specs')
    commit('.gitignore', 'specs/\n')
    if Path('specs').exists():
        os.rename('specs', 'moved')
    cli('gather', f'{d}/out')
    assert Path('specs').is_dir()
    # As a link to another ignored folder.
    os.rename('specs', 'moved/specs')
    os.symlink('moved/specs', 'specs')
    for name in ('new', 'old', 'm\nid'):
        Path(f'specs/{name}.md').write_text('x\n')
    os.utime('specs/old.md', (1, 1))
    os.utime('specs/m\nid.md', (2, 2))
    Path('moved/.gitignore').write_text('*\n')
    Path('moved/other.md').write_text('x\n')
    out = cli('gather', f'{d}/out')[1]
    assert f'Specs: {d}/notes/moved/specs\n  existing, newest first (3): new, m?id, old\n' in out, out

    # Specs go inside a bare repository, so they outlive a worktree and two repositories in one folder don't share them. In a mirror clone the local
    # branches are kept as they are.
    for name, kind in (('.bare', '--bare'), ('m.git', '--mirror')):
        os.chdir(d)
        g('clone', '-q', kind, 'origin.git', name)
        g('--git-dir', name, 'worktree', 'add', '-q', '-b', 'task', f'{d}/wt-{name}', 'main')
        os.chdir(f'wt-{name}')
        mine = commit('mine.py', 'x\n')
        g('branch', 'side')
        g('branch', '-f', 'stacked')  # on origin too, but older there
        Path(d, 'specs').mkdir(exist_ok=True)
        Path(d, 'specs/before.md').write_text('x\n')
        for _ in range(2):
            out = cli('gather', f'{d}/out')[1]
            assert ('  existing, newest first (1): ../../specs/before\n' in out) == (name == '.bare'), out
            assert f'Base: origin/main at {new}\n' in out and f'Specs: {d}/{name}/specs\n' in out, out
        g('-C', f'{d}/other', 'commit', '-q', '--allow-empty', '-m', name)
        g('-C', f'{d}/other', 'push', '-q', '-f', 'origin', 'HEAD:stacked')
        assert f"Base: origin/stacked at {g('-C', f'{d}/other', 'rev-parse', 'HEAD')}\n" in cli('gather', f'{d}/out', '--base', 'stacked')[1]
        assert {g('rev-parse', f'refs/heads/{b}') for b in ('task', 'side', 'stacked')} == {mine}, name

    # The git dir of a submodule is in no checkout: use the current one.
    os.chdir(f'{d}/own')
    g('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', f'{d}/origin.git', 'sub')
    os.chdir('sub')
    assert f'Specs: {d}/own/sub/specs\n' in cli('gather', f'{d}/out')[1]
    # specs/ is itself a submodule: a file in it would block its checkout.
    os.chdir(f'{d}/new')
    g('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', f'{d}/origin.git', 'specs')
    assert "NO SPECS FOLDER: fatal: Pathspec" in cli('gather', f'{d}/out')[1]
    assert g('-C', 'specs', 'status', '--porcelain') == ''

    # A repository can hold files that git takes for a repository of its own, with a command in its config. gather must not run it.
    for name in ('specs', 'specs/plan-task'):
        os.chdir(d)
        g('init', '-q', '-b', 'main', f'evil-{len(name)}')
        os.chdir(f'evil-{len(name)}')
        config = f'[core]\nrepositoryformatversion = 0\nbare = false\nworktree = .\nfsmonitor = "touch {d}/ran; false"\n'
        for path, content in (('a.md', 'x\n'), (f'{name}/objects/x', ''), (f'{name}/refs/x', ''), (f'{name}/config', config), (f'{name}/HEAD', 'ref: refs/heads/main\n')):
            commit(path, content)
        assert 'Specs: ' in cli('gather', f'{d}/out')[1] and not Path(d, 'ran').exists(), name
        real_run('git', '-C', name, 'status')
        assert Path(d, 'ran').exists(), 'the command does run when git runs in that folder'
        os.unlink(f'{d}/ran')
    os.chdir('/')

print('ok')
