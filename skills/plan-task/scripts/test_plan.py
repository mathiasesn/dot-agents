import contextlib
import io
import json
import os
import subprocess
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
       {'number': 8, 'title': 'known', 'headRefName': 'y', 'files': [{'path': 'app/api.py'}]},
       {'number': 9, 'title': 'elsewhere', 'headRefName': 'z', 'files': [{'path': 'lib/api.py'}]},
       {'number': 10, 'title': 'own', 'headRefName': 'abc-12-export', 'files': [{'path': 'app/api.py'}]},
       {'number': 11, 'title': 'hooks', 'headRefName': 'w', 'files': [{'path': 'hooks/pre-commit'}], 'changedFiles': 314}]
PR = {'number': 5, 'title': 'Export', 'url': 'https://github.com/o/r/pull/5', 'state': 'OPEN', 'body': 'See ABC-9, utf-8',
      'comments': [{'author': {'login': 'ann'}, 'body': 'Use 60 per minute'}], 'baseRefName': 'main',
      'reviews': [{'author': {'login': 'cy'}, 'body': 'Add a dry run'}], 'headRefName': 'f', 'files': [{'path': 'app/api.py'}]}


def thread(body, line, old, total):
    return {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [
        {'isResolved': True, 'isOutdated': line is None, 'path': 'app/api.py', 'line': line, 'originalLine': old,
         'comments': {'totalCount': total, 'nodes': [{'author': {'login': 'bo'}, 'body': body}]}}]}}}}}


gh_error = ''  # what gh says when it can't answer anything


def fake_run(*cmd):
    if cmd[0] != 'gh':
        return real_run(*cmd)
    reply, error = None, gh_error
    if not gh_error:
        if cmd[1:3] == ('pr', 'list'):
            reply = json.dumps(PRS)
        elif cmd[1:3] == ('api', 'graphql'):  # two pages, one JSON document each
            reply = json.dumps(thread('keep the guard', 2, 2, 1)) + json.dumps(thread('second page', None, 7, 120))
        elif cmd[1:3] == ('pr', 'view') and cmd[3] in ('5', 'https://github.com/o/r/pull/5', 'abc-12-export'):
            reply = json.dumps(PR)
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '12':
            reply = json.dumps({k: PR[k] for k in ('title', 'url', 'state', 'body', 'comments')} | {'number': 12})
        else:
            error = 'Could not resolve to a PullRequest' if cmd[3].isdigit() else 'no pull requests found for branch'
    return subprocess.CompletedProcess(cmd, 1 if reply is None else 0, reply or '', error)


def g(*a):
    return subprocess.run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()


def cli(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), patch.object(plan, 'run', fake_run):
        code = plan.main(list(args))
    return code or 0, buf.getvalue()


SPEC = '''# T
## Problem / Why
`app/api.py:2` drops the row (`:3`), at 21:00, see http://localhost:3000.
## Goals
g
## Non-goals
n
## Files and interfaces
- `app/api.py` and new `app/new.py`. Known overlap: #8.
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
         'hooks/pre-commit': 'one\ntwo\n', 'app/(auth)/[id].ts': 'page\n', 'docs/café.md': '\n\nthird\n', 'Makefile': 'all:\n'}


def commit(name, text):
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text)
    g('add', '.')
    g('commit', '-qm', name)
    return g('rev-parse', 'HEAD')


assert plan.run('no-such-command').returncode == 127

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
    code, out = cli('gather', f'{d}/out', '#5')
    assert code == 0 and str(specs) in out and (specs / '.gitignore').read_text() == '*\n', out
    assert 'Jira: possible, from the branch name: ABC-12; also mentioned: ABC-9\n' in out, out
    assert 'Use 60 per minute' in out and 'Add a dry run' in out and 'app/api.py:2 (resolved)' in out and 'keep the guard' in out
    assert out.count('## PR #5') == 1, 'the PR named and found from the branch is one PR'
    assert 'app/api.py:7 (resolved, outdated)\n**bo**: second page\nTRUNCATED: 1 of 120 comments' in out, out
    assert 'keep the guard' in Path(d, 'out', 'context.md').read_text()
    assert '## PR #5' in cli('gather', f'{d}/out')[1], 'the PR of the branch is read without naming it'
    assert (specs / '.gitignore').read_text() == '*\n'
    assert g('-C', f'{d}/repo', 'status', '--porcelain') == ''
    assert '## Issue #12' in cli('gather', f'{d}/out', '12')[1]

    # The base is what origin has now, not the local branch that is behind it.
    for args in ((), ('--base', 'main')):
        out = cli('gather', f'{d}/out', *args)[1]
        assert f'Base: origin/main at {new[:9]}\n' in out and '1 commits behind the base; read code with git show' in out, out
    g('checkout', '-q', '-b', 'stacked', 'origin/main')
    g('push', '-q', 'origin', 'stacked')
    ahead = commit('app/more.py', 'more = 1\n')
    assert f'Base: stacked at {ahead[:9]}\n' in cli('gather', f'{d}/out', '--base', 'stacked')[1], 'commits not pushed yet count'
    g('checkout', '-q', 'abc-12-export')
    g('push', '-q', 'origin', f'{old}:refs/heads/development')
    assert f'Base: origin/development at {old[:9]}\n' in cli('gather', f'{d}/out')[1]
    assert f'Base: origin/main at {new[:9]}\n' in cli('gather', f'{d}/out', '--base', 'main')[1]
    g('push', '-q', 'origin', ':development')

    spec = specs / 'x.md'

    def checked(text, *args):
        spec.write_text(text)
        return cli('check', str(spec), *args)

    code, out = checked(SPEC.replace('\ng\n', '\nOn node:22, ~15:30 or 2026-01-02T10:00+02:00.\n'))
    assert code == 0 and 'FIX' not in out and 'NOT CHECKED' not in out, out
    assert 'app/api.py:2  |  rows = rows[:-1]' in out and 'app/api.py:3  |  return rows' in out, out
    assert ':00' not in out and ':3000' not in out
    assert 'NOT AT THE BASE (fine for new files, otherwise fix the name): app/new.py' in out
    assert 'NOT IN THE SPEC: open PR #7' in out and '\nopen PR #8' in out and '#9' not in out and '#10' not in out, out
    assert 'PARTLY READ: only the first 100 files of #11 (314 files)' in out, out

    # "none" with a note is still none, and installed dependencies are not in git.
    code, out = checked(SPEC.replace('\nnone\n', '\n- (none: all settled)\n').replace('\ng\n', '\n`node_modules/h3/index.mjs:71`, `:73`\n'))
    assert code == 0 and 'node_modules/h3/index.mjs:71' not in out, out
    for none in ('**None**', 'None.', 'No open questions.'):
        assert checked(SPEC.replace('\nnone\n', f'\n{none}\n'))[0] == 0, none

    # The code is read at the base, not from disk.
    Path('app/api.py').write_text('changed\n')
    assert 'app/api.py:2  |  rows = rows[:-1]' in checked(SPEC)[1]

    # Each way to write a correct citation: (what the spec says, what the check shows).
    for cite, want in (
        ('(app/api.py:2)', 'app/api.py:2  |  rows'),
        ('[the export](app/api.py:2)', 'app/api.py:2  |  rows'),
        ('[app/api.py:2]', 'app/api.py:2  |  rows'),
        ('app/api.py:2:5', 'app/api.py:2  |  rows'),
        (f'{d}/wt/app/api.py:2', 'app/api.py:2  |  rows'),
        ('(app/(auth)/[id].ts:1)', 'app/(auth)/[id].ts:1  |  page'),
        ('hooks/pre-commit:2', 'hooks/pre-commit:2  |  two'),
        ('docs/café.md:3', 'docs/café.md:3  |  third'),
        ('app/latin1.py:1', 'app/latin1.py:1  |  caf'),
        ('`app/api.py:1`, then `hooks/pre-commit` (`:2`)', 'hooks/pre-commit:2  |  two'),
        ('app/api.py. The return at :3', 'app/api.py:3  |  return rows'),
        # Not in this repository, or not a file at all: never a reason to stop.
        ('../sibling/x.py:3', '../sibling/x.py:3  |  outside'),
        ('~/notes/x.py:3', '~/notes/x.py:3  |  outside'),
        ('db.internal:5432', 'db.internal:5432  |  not a file'),
        ('`app/api.py:1` listens on `:8080`', 'app/api.py:8080  |  the file has 3 lines'),
    ):
        code, out = checked(SPEC.replace('\ng\n', f'\nsee {cite}.\n'))
        assert code == 0 and want in out, (cite, out)

    # Each of these must stop the hand-over.
    for old_text, text, want in (
        ('api.py:2', 'api.py:99', 'app/api.py:99: the file has 3 lines'),
        ('api.py:2', 'gone.py:2', 'app/gone.py:2: no such file'),
        ('app/api.py:2', 'gone.py:2', 'gone.py:2: no such file'),
        ('app/api.py:2', 'Makefile:9', 'Makefile:9: the file has 1 lines'),
        ('## Non-goals\n', '', 'section missing: Non-goals'),
        ('\nnone\n', '\n- [ ] Which limit?\n', 'open question: - [ ] Which limit?'),
        ('\nnone\n', '\nNone of the callers retry\n', 'open question: None of the callers'),
        ('\nnone\n', '\nNone - but which limit?\n', 'open question: None - but'),
        ('\ng\n', '\n[UNRESOLVED: limit]\n', 'unresolved: [UNRESOLVED: limit]'),
    ):
        assert old_text in SPEC
        code, out = checked(SPEC.replace(old_text, text))
        assert code == 1 and want in out, (want, out)

    # Files without an extension, or named in a link, count for the overlap with open PRs.
    for name in ('`hooks/pre-commit`', '(hooks/pre-commit)', '[hook](hooks/pre-commit)'):
        assert 'open PR #11' in checked(SPEC.replace('`app/new.py`', name))[1], name

    # Two files share the name: say so, unless the spec names one of them in full.
    assert 'api.py:2  |  AMBIGUOUS: app/api.py, lib/api.py' in checked(SPEC.replace('app/api.py', 'api.py'))[1]
    assert 'api.py:2  |  rows' in checked(SPEC.replace('app/api.py:2', 'api.py:2'))[1]

    # Without gh both commands still work, and say what they could not read. A failed PR read is not shown as an issue.
    gh_error = 'HTTP 502'
    code, out = checked(SPEC)
    assert code == 0 and 'NOT READ: gh pr list' in out
    code, out = cli('gather', f'{d}/out2', '#5')
    assert code == 0 and 'NOT READ: gh pr view 5: HTTP 502' in out and 'Specs:' in out and 'Issue' not in out, out
    assert 'NOT READ: gh pr view abc-12-export' in out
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

    # The git dir of a bare repository or a submodule is in no checkout: use the current one.
    os.chdir(d)
    g('clone', '-q', '--bare', 'origin.git', 'hidden/.git')
    for i, bare in enumerate(('origin.git', 'hidden/.git')):
        os.chdir(d)
        g('--git-dir', bare, 'worktree', 'add', '-q', f'{d}/bare{i}', 'main')
        os.chdir(f'bare{i}')
        for _ in range(2):
            assert f'Specs: {d}/bare{i}/specs\n' in cli('gather', f'{d}/out')[1]
        assert Path('specs/.gitignore').read_text() == '*\n'
    os.chdir('/')

print('ok')
