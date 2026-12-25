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
       {'number': 9, 'title': 'elsewhere', 'headRefName': 'z', 'files': [{'path': 'lib/api.py'}]}]
PR = {'number': 5, 'title': 'Export', 'url': 'https://github.com/o/r/pull/5', 'state': 'OPEN', 'body': 'See ABC-9, utf-8',
      'comments': [{'author': {'login': 'ann'}, 'body': 'Use 60 per minute'}], 'reviews': [], 'baseRefName': 'main',
      'headRefName': 'f', 'files': [{'path': 'app/api.py'}]}
THREADS = {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [
    {'isResolved': True, 'isOutdated': False, 'path': 'app/api.py', 'line': 2,
     'comments': {'nodes': [{'author': {'login': 'bo'}, 'body': 'keep the guard'}]}}]}}}}}
gh_down = False


def fake_run(*cmd):
    if cmd[0] != 'gh':
        return real_run(*cmd)
    reply = None if gh_down else {('pr', 'list'): PRS, ('api', 'graphql'): THREADS}.get(cmd[1:3])
    if cmd[1:3] == ('pr', 'view') and cmd[3] in ('5', 'https://github.com/o/r/pull/5') and not gh_down:
        reply = PR
    return subprocess.CompletedProcess(cmd, 0 if reply is not None else 1, json.dumps(reply), 'not logged in')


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
```bash
## Open questions
```
## Open questions
none
'''

with tempfile.TemporaryDirectory() as d:
    os.chdir(d)
    g('init', '-q', '-b', 'main', 'repo')
    os.chdir('repo')
    for path in ('app/api.py', 'lib/api.py'):
        Path(path).parent.mkdir()
        Path(path).write_text('def export():\n    rows = rows[:-1]\n    return rows\n')
    g('add', '.')
    g('commit', '-qm', 'one')
    g('worktree', 'add', '-q', '../wt', '-b', 'abc-12-export')
    os.chdir('../wt')

    # From a worktree the specs go to the main checkout, ignored, and an existing .gitignore is kept.
    specs = Path(d, 'repo', 'specs')
    code, out = cli('gather', f'{d}/out', '#5')
    assert code == 0 and str(specs) in out and (specs / '.gitignore').read_text() == '*\n', out
    assert 'Jira: ABC-12; also mentioned: ABC-9\n' in out, out
    assert 'Use 60 per minute' in out and 'app/api.py:2 (resolved)' in out and 'keep the guard' in out
    assert 'keep the guard' in Path(d, 'out', 'context.md').read_text()
    cli('gather', f'{d}/out')
    assert (specs / '.gitignore').read_text() == '*\n'
    assert g('-C', f'{d}/repo', 'status', '--porcelain') == ''

    spec = specs / 'x.md'
    spec.write_text(SPEC)
    code, out = cli('check', str(spec))
    assert code == 0 and 'FIX' not in out, out
    assert 'app/api.py:2  |  rows = rows[:-1]' in out and 'app/api.py:3  |  return rows' in out, out
    assert ':00' not in out and ':3000' not in out
    assert 'NOT AT THE BASE (fine for new files, otherwise fix the name): app/new.py' in out
    assert 'NOT IN THE SPEC: open PR #7' in out and '\nopen PR #8' in out and '#9' not in out, out

    # "none" with a note is still none, and installed dependencies are not in git.
    spec.write_text(SPEC.replace('\nnone\n', '\n- (none: all settled)\n').replace('\ng\n', '\n`node_modules/h3/index.mjs:71`, `:73`\n'))
    code, out = cli('check', str(spec))
    assert code == 0 and 'node_modules/h3/index.mjs:71' not in out, out

    # The code is read at the base, not from disk.
    Path('app/api.py').write_text('changed\n')
    assert 'app/api.py:2  |  rows = rows[:-1]' in cli('check', str(spec))[1]

    # Each of these must stop the hand-over.
    for old, new, want in (
        ('api.py:2', 'api.py:99', 'app/api.py:99: the file has 3 lines'),
        ('api.py:2', 'gone.py:2', 'app/gone.py:2: no such file'),
        ('## Non-goals\n', '', 'section missing: Non-goals'),
        ('\nnone\n', '\n- [ ] Which limit?\n', 'open question: - [ ] Which limit?'),
        ('\ng\n', '\n[UNRESOLVED: limit]\n', 'unresolved: [UNRESOLVED: limit]'),
    ):
        assert old in SPEC
        spec.write_text(SPEC.replace(old, new))
        code, out = cli('check', str(spec))
        assert code == 1 and want in out, (want, out)

    # Two files share the name: say so, unless the spec names one of them in full.
    spec.write_text(SPEC.replace('app/api.py', 'api.py'))
    assert 'api.py:2  |  AMBIGUOUS: app/api.py, lib/api.py' in cli('check', str(spec))[1]
    spec.write_text(SPEC.replace('app/api.py:2', 'api.py:2'))
    assert 'api.py:2  |  rows' in cli('check', str(spec))[1]

    # Without gh both commands still work, and say what they could not read.
    gh_down = True
    spec.write_text(SPEC)
    code, out = cli('check', str(spec))
    assert code == 0 and 'NOT READ: gh pr list' in out
    code, out = cli('gather', f'{d}/out2', '#5')
    assert code == 0 and 'NOT READ: gh issue view 5' in out and 'Specs:' in out
    os.chdir('/')

print('ok')
