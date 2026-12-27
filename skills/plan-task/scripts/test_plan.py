import contextlib
import io
import json
import os
import re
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
       {'number': 11, 'title': 'hooks', 'headRefName': 'w', 'files': [{'path': 'hooks/pre-commit'}], 'changedFiles': 314},
       {'number': 13, 'title': 'fork', 'headRefName': 'abc-12-export', 'isCrossRepository': True, 'files': [{'path': 'app/api.py'}]},
       {'number': 14, 'title': 'adds', 'headRefName': 'v', 'files': [{'path': 'fresh/orch.py'}]},
       {'number': 15, 'title': 'route', 'headRefName': 'u', 'files': [{'path': 'app/[id]/page.ts'}]}]
PR = {'number': 5, 'title': 'Export', 'url': 'https://github.com/o/r/pull/5', 'state': 'OPEN', 'body': 'See ABC-9, utf-8, ISO-8601',
      'comments': [{'author': {'login': 'ann'}, 'body': 'Use 60 per minute'}], 'baseRefName': 'main',
      'reviews': [{'author': {'login': 'cy'}, 'body': 'Add a dry run'}], 'headRefName': 'f', 'files': [{'path': 'app/api.py'}]}


def thread(body, line, old, total):
    return {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [
        {'isResolved': True, 'isOutdated': line is None, 'path': 'app/api.py', 'line': line, 'originalLine': old,
         'comments': {'totalCount': total, 'nodes': [{'author': {'login': 'bo'}, 'body': body}]}}]}}}}}


gh_error = ''  # what gh says when it can't answer anything
pr_state = 'OPEN'
calls = []


def fake_run(*cmd):
    if cmd[0] != 'gh':
        return real_run(*cmd)
    calls.append(' '.join(cmd))
    reply, error = None, gh_error
    if not gh_error:
        if cmd[1:3] == ('pr', 'list'):
            reply = json.dumps(PRS)
        elif cmd[1:3] == ('api', 'graphql'):  # two pages, one JSON document each
            reply = json.dumps(thread('keep the guard', 2, 2, 1)) + json.dumps(thread('second page', None, 7, 120))
        elif cmd[1:3] == ('pr', 'view') and cmd[3] in ('5', 'https://github.com/o/r/pull/5', 'abc-12-export'):
            reply = json.dumps(PR | {'state': pr_state})
        elif cmd[1:3] == ('pr', 'view') and cmd[4:6] == ('-R', 'ghe.example.com/a/b'):
            reply = json.dumps(PR | {'number': 6, 'title': 'TE-123 add', 'url': 'https://ghe.example.com/a/b/pull/6'})
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '12':
            reply = json.dumps({k: PR[k] for k in ('title', 'url', 'state', 'body', 'comments')} | {'number': 12, 'url': 'https://github.com/o/r/issues/12'})
        elif cmd[1:3] == ('issue', 'view') and cmd[3] == '5':  # gh shows a PR as an issue too
            reply = json.dumps({k: PR[k] for k in ('title', 'url', 'state', 'body', 'comments')} | {'number': 5})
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
`app/api.py:2` drops the row (`app/api.py:3`), at 21:00, see http://localhost:3000.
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
         'hooks/pre-commit': 'one\ntwo\n', 'app/(auth)/[id].ts': 'page\n', 'docs/café.md': '\n\nthird\n', 'Makefile': 'all:\n',
         'bin/web': 'run\n', '.env.example': 'X=1\n', 'docs/my file.md': 'a\nspaced\n', 'x/deploy.sh': 'x\n'}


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
    for link, target in (('CLAUDE.md', 'docs/café.md'), ('linked', 'app'), ('away', '/nowhere')):
        os.symlink(target, link)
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
    assert 'Jira: possible, from the branch or title: ABC-12; also mentioned: ABC-9\n' in out, out
    assert 'Use 60 per minute' in out and 'Add a dry run' in out and 'app/api.py:2 (resolved)' in out and 'keep the guard' in out
    assert out.count('## PR #5') == 1, 'the PR named and found from the branch is one PR'
    assert 'app/api.py:7 (resolved, outdated)\n**bo**: second page\nTRUNCATED: 1 of 120 comments' in out, out
    assert 'keep the guard' in Path(d, 'out', 'context.md').read_text()
    assert '## PR #5' in cli('gather', f'{d}/out')[1], 'the PR of the branch is read without naming it'
    assert (specs / '.gitignore').read_text() == '*\n'
    assert g('-C', f'{d}/repo', 'status', '--porcelain') == ''
    assert '## Issue #12' in cli('gather', f'{d}/out', '12')[1]

    assert '## Issue' not in cli('gather', f'{d}/out', 'https://github.com/o/r/issues/5')[1], 'the /issues/ link of a PR'

    # A PR in another repository or on GitHub Enterprise is read there. A key in a title counts, one in a host name doesn't.
    calls.clear()
    out = cli('gather', f'{d}/out', 'https://ghe.example.com/a/b/pull/6', 'https://my-team-1.atlassian.net/browse/ABC-45')[1]
    assert '## PR #6' in out and 'Jira: ABC-45; possible, from the branch or title: ABC-12, TE-123;' in out, out
    assert any('graphql --hostname ghe.example.com' in c and 'owner=a -f repo=b' in c for c in calls), calls
    pr_state = 'MERGED'
    assert '## PR #5' not in cli('gather', f'{d}/out')[1], 'only an open PR of the branch is context'
    pr_state = 'OPEN'
    PR['body'] += 'x' * 12000
    out = cli('gather', f'{d}/out', '#5')[1]
    assert 'cut: read the rest in' in out and 'second page' not in out and 'second page' in Path(d, 'out', 'context.md').read_text()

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
    g('-C', '../other', 'push', '-q', 'origin', ':development')
    assert f'Base: origin/main at {new[:9]}\n' in cli('gather', f'{d}/out')[1], 'a branch deleted on origin is not the base'
    previous = g('rev-parse', 'HEAD~1')
    g('remote', 'set-head', 'origin', 'main')
    for name in ('HEAD~1', 'HEAD^', '@~1'):
        assert f'Base: {name} at {previous[:9]}\n' in cli('gather', f'{d}/out', '--base', name)[1], name
    os.rename('../origin.git', '../gone.git')
    assert 'FETCH FAILED' in cli('gather', f'{d}/out')[1]
    os.rename('../gone.git', '../origin.git')

    spec = specs / 'x.md'
    (specs / 'older.md').write_text('old\n')

    def checked(text, *args):
        spec.write_text(text)
        return cli('check', str(spec), *args)

    code, out = checked(SPEC.replace('\ng\n', '\nOn node:22, ~15:30 or 2026-01-02T10:00+02:00.\n'))
    assert code == 0 and 'FIX' not in out and 'NOT CHECKED' not in out, out
    assert 'app/api.py:2  |  rows = rows[:-1]' in out and 'app/api.py:3  |  return rows' in out, out
    assert ':00' not in out and ':3000' not in out
    assert 'NOT AT THE BASE (fine for new files, otherwise fix the name): app/new.py' in out
    assert 'NOT IN THE SPEC: open PR #7' in out and '\nopen PR #8' in out and '#9' not in out and '#10' not in out, out
    assert 'open PR #13 (fork)' in out, 'a fork can use the same branch name'
    assert 'PARTLY READ: only the first 100 files of #11 (314 files)' in out, out

    # "none" with a note is still none, and installed dependencies are not in git.
    code, out = checked(SPEC.replace('\nnone\n', '\n- (none: all settled)\n').replace('\ng\n', '\n`node_modules/h3/index.mjs:71`\n'))
    assert code == 0 and 'node_modules/h3/index.mjs:71  |  an installed package' in out, out
    for none in ('**None**', 'None.', 'No open questions.', '', '---\nnone\n***', '### Deferred\nnone', 'None (see Defaults)', 'None — all settled.',
                 '_(none — resolved.)_', '_None -- resolved._', '_None. Ready for sign-off._', '*(none — resolved during planning)*',
                 '*(none — resolved; see Proposed approach and Acceptance criteria.)*'):
        assert checked(SPEC.replace('\nnone\n', f'\n{none}\n'))[0] == 0, none

    # The code is read at the base, not from disk.
    Path('app/api.py').write_text('changed\n')
    assert 'app/api.py:2  |  rows = rows[:-1]' in checked(SPEC)[1]

    # Each way to write a correct citation: (what the spec says, what the check shows). The spec has no other citation.
    plain = SPEC.replace('`app/api.py:2` drops the row (`app/api.py:3`)', 'It drops the row')
    g('update-index', '--add', '--cacheinfo', f'160000,{old},vendor/lib')
    g('commit', '-qm', 'submodule')
    for cite, want in (
        ('(app/api.py:2)', 'app/api.py:2  |  rows'),
        ('[the export](app/api.py:2)', 'app/api.py:2  |  rows'),
        ('[app/api.py:2]', 'app/api.py:2  |  rows'),
        ('app/api.py:2:5', 'app/api.py:2  |  rows'),
        ('handler(app/api.py:2)', 'app/api.py:2  |  rows'),
        ('rows[app/api.py:2]', 'app/api.py:2  |  rows'),
        ('+app/api.py:2', '- app/api.py:2  |  rows'),
        ('_app/api.py:2_', '- app/api.py:2  |  rows'),
        ('CLAUDE.md:3', 'CLAUDE.md:3  |  third'),
        ('linked/api.py:2', 'linked/api.py:2  |  rows'),
        ('docs/my file.md:2', 'docs/my file.md:2  |  spaced'),
        ('./linked/api.py:2', 'linked/api.py:2  |  rows'),
        ('**app/api.py**:2', '- app/api.py:2  |  rows'),
        ('**linked/api.py:2**', '- linked/api.py:2  |  rows'),
        ('app/api.py:2–3', 'app/api.py:2-3  |  rows'),
        ('app/api.py:2:return', 'app/api.py:2  |  rows'),
        ('app/api.py:2::test_x', 'app/api.py:2  |  rows'),
        ('gone.py:2', 'gone.py:2  |  not a file'),
        ('vendor/lib/x.py:3', 'vendor/lib/x.py:3  |  in a submodule'),
        (f'{d}/wt/app/api.py:2', 'app/api.py:2  |  rows'),
        ('(app/(auth)/[id].ts:1)', 'app/(auth)/[id].ts:1  |  page'),
        ('hooks/pre-commit:2', 'hooks/pre-commit:2  |  two'),
        ('docs/café.md:3', 'docs/café.md:3  |  third'),
        ('app/latin1.py:1', 'app/latin1.py:1  |  caf'),
        # Not in this repository, or not a file at all: never a reason to stop.
        ('$HOME/x.py:3', '$HOME/x.py:3  |  outside'),
        ('**/etc/hosts.py:3**', '- /etc/hosts.py:3  |  outside'),
        ('__~/notes/x.py:3__', '- ~/notes/x.py:3  |  outside'),
        ('docs.py:443 or Node.py:18', 'docs.py:443  |  not a file'),
        ('export():3', 'export():3  |  not a file'),
        ('connect to web:3000', 'web:3000  |  the file has 1 lines'),
        ('api.example.sh:443', 'api.example.sh:443  |  not a file'),
        ('`api.example.sh:443`', 'api.example.sh:443  |  not a file'),
        ('`db.example:5432`', 'db.example:5432  |  not a file'),
        ('ghcr.io/org/app.py:12', 'ghcr.io/org/app.py:12  |  not a file'),
        ('specs/older.md:12', 'specs/older.md:12  |  a local spec'),
        ('`away:1`', 'away:1  |  a link'),
        ('./app/api.py:2', 'app/api.py:2  |  rows'),
        ('../sibling/x.py:3', '../sibling/x.py:3  |  outside'),
        ('~/notes/x.py:3', '~/notes/x.py:3  |  outside'),
        ('db.internal:5432', 'db.internal:5432  |  not a file'),
    ):
        code, out = checked(plain.replace('\ng\n', f'\nsee {cite}.\n'), '--base', 'HEAD')
        assert code == 0 and want in out, (cite, out)

    # A line number written any other way is shown with its words, never matched to a file and never dropped.
    for cite in ('app/api.py#L99', 'app/api.py:L99', 'app/api.py (L99)', 'app/api.py, Line 99', 'app/api.py lines: 7 and 99', 'app/api.py: 99',
                 'app/api.py:#99', '`app/api.py`:99', '"app/api.py":99', '| app/api.py |:99|', 'app/api.py:2, 99',
                 'app/api.py:2;99', 'app/api.py:2 and 99', 'app/api.py:99abc', 'gone.py: 99', 'the return at :99', '`export()`:99',
                 'line 99 of app/b.py', 'https://github.com/o/r/blob/main/app/api.py#L99'):
        code, out = checked(plain.replace('\ng\n', f'\nsee {cite}.\n'), '--base', 'HEAD')
        assert code == 0 and re.search(r'- see .*99.*  \|  not path:line', out) and 'app/api.py:99' not in re.sub(r'- see .*', '', out), (cite, out)
    for text in ('postgres:16', 'at 21:00, 22 people', '{"a":1, "b":22}', 'http://localhost:3000/L', '`app/b.py`: #12', 'v1.2.3', 'x:1:2:3:4'):
        assert 'NOT CHECKED' not in checked(plain.replace('\ng\n', f'\nsee {text}.\n'))[1], text

    # Each of these must stop the hand-over.
    for old_text, text, want in (
        ('api.py:2', 'api.py:99', 'app/api.py:99: the file has 3 lines'),
        ('api.py:2', 'gone.py:2', 'app/gone.py:2: no such file'),
        ('app/api.py:2', 'gone.py:2', 'gone.py:2: no such file'),
        ('app/api.py:2', '_api.py:2', '_api.py:2: no such file'),
        ('api.py:2', 'gone.toml:2', 'app/gone.toml:2: no such file'),
        ('app/api.py:2', 'Makefile:9', 'Makefile:9: the file has 1 lines'),
        ('api.py:2', 'api.py:0', 'app/api.py:0: the file has 3 lines'),
        ('api.py:2', 'api.py:3-2', 'app/api.py:3-2: the file has 3 lines'),
        ('app/api.py:2', 'CLAUDE.md:9', 'CLAUDE.md:9: the file has 3 lines'),
        ('\nn\n', '\n\n', 'section empty: Non-goals'),
        ('\nn\n', '\n-\n', 'section empty: Non-goals'),
        ('\nnone\n', '\nNone, except whether to drop the table\n', 'open question: None, except'),
        ('\nnone\n', '\nnone; the limit still needs a decision\n', 'open question: none; the'),
        ('\nnone\n', '\nNone (the limit is still TBD)\n', 'open question: None (the'),
        *(('\nnone\n', f'\n{q}\n', f'open question: {q}') for q in (
            "None. The retention period isn't decided.", 'None (TBC)', 'None (yet)', 'None (for now)', 'None — nothing is decided yet.',
            'None (ask Ann about the limit)', 'None. Decided later', 'None: waiting on design, rest resolved', 'None decided', 'None (resolved?)')),
        ('\nnone\n', '\nNone (which limit?)\n', 'open question: None (which'),
        ('\nnone\n', '\nNone: to be decided\n', 'open question: None: to be'),
        ('\nnone\n', '\nnone. The limit is 10 or 100\n', 'open question: none. The'),
        ('\nnone\n', '\n### Pick the limit\n', 'open question: ### Pick'),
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

    # A quoted marker is text about the marker. A misspelled name without a line number is shown.
    assert checked(SPEC.replace('\ng\n', '\nThe `[UNRESOLVED: x]` marker\n```\n[UNRESOLVED: y]\n```\n'))[0] == 0
    assert 'otherwise fix the name): app/new.py, gone.py\n' in checked(SPEC.replace('\ng\n', '\n`gone.py`, `obj.attr`\n'))[1]

    # New files, folders and patterns are compared too. Without that section, every file the spec names is.
    for name, prs in (('fresh/orch.py', [14]), ('`orch.py`', [14]), ('fresh/', [14]), ('fresh/*.py', [14]), ('**fresh/orch.py**', [14]), ('_api.py', []),
                      ('every `**/` folder', []), ('fresh/**/*.py', [14]), ('app/[id]/*.ts', [15]), ('linked/api.py', [7, 8, 13])):
        out = checked(SPEC.replace('`app/api.py` and new `app/new.py`', name))[1]
        assert [n for n in (7, 8, 9, 13, 14, 15) if f'open PR #{n} ' in out] == prs, (name, out)
    for name in ('../x/app/api.py', 'node_modules/x/app/api.py'):
        assert 'PARTLY READ' not in checked(SPEC.replace('`app/api.py` and new `app/new.py`', name))[1], 'nothing here to compare'
    assert 'NOT COMPARED' in checked(SPEC.replace('app/api.py', 'api.py'))[1]
    assert 'open PR #7' in checked(SPEC.replace('## Files and interfaces\n', ''))[1]

    with patch.object(plan, 'MAX_PRS', len(PRS)):
        assert f'PARTLY READ: only the newest {len(PRS)} open PRs' in checked(SPEC)[1]

    # A code block is closed by a fence like the one that opened it.
    nested = '````md\n```\n````\n'
    assert checked(SPEC.replace('## Goals\n', nested + '## Goals\n'))[0] == 0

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

    os.chdir(d)
    g('init', '-q', '-b', 'main', 'new')
    os.chdir('new')
    commit('a.py', 'x\n')
    Path('specs').mkdir()
    Path('specs/a_spec.rb').write_text('x\n')
    assert f'Specs: {d}/new/specs/plan-task\n' in cli('gather', f'{d}/out')[1], 'own files not in git yet count too'

    # Notes a project tracks in specs/, and the lines of its own .gitignore, are kept.
    os.chdir(d)
    g('init', '-q', '-b', 'main', 'notes')
    os.chdir('notes')
    commit('specs/a.md', 'x\n')
    for _ in range(2):
        assert f'Specs: {d}/notes/specs/plan-task\n' in cli('gather', f'{d}/out')[1]
        Path('specs/plan-task/.gitignore').write_text('keep\n')
    cli('gather', f'{d}/out')
    assert Path('specs/plan-task/.gitignore').read_text() == 'keep\n*\n'
    # An ignored folder that is not there yet is made.
    g('rm', '-rq', 'specs')
    commit('.gitignore', 'specs/\n')
    if Path('specs').exists():
        os.rename('specs', 'moved')
    cli('gather', f'{d}/out')
    assert Path('specs').is_dir()

    # Specs go next to a bare repository, so they outlive a worktree. In a mirror clone the local branches are kept as they are.
    for name, kind, bare in (('plain', '--bare', '.bare'), ('mirror', '--mirror', 'm.git')):
        os.makedirs(f'{d}/{name}')
        os.chdir(f'{d}/{name}')
        g('clone', '-q', kind, '../origin.git', bare)
        g('--git-dir', bare, 'worktree', 'add', '-q', '-b', 'task', 'wt', 'main')
        os.chdir('wt')
        mine = commit('mine.py', 'x\n')
        g('branch', 'side')
        g('branch', '-f', 'stacked')  # on origin too, but older there
        out = cli('gather', f'{d}/out')[1]
        assert f'Base: origin/main at {new[:9]}\n' in out and f'Specs: {d}/{name}/specs\n' in out and 'FETCH FAILED' not in out, out
        assert Path('../specs/.gitignore').read_text() == '*\n'
        assert {g('rev-parse', f'refs/heads/{b}') for b in ('task', 'side', 'stacked')} == {mine}, name

    # The git dir of a submodule is in no checkout: use the current one.
    os.chdir(f'{d}/own')
    g('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', f'{d}/origin.git', 'sub')
    os.chdir('sub')
    assert f'Specs: {d}/own/sub/specs\n' in cli('gather', f'{d}/out')[1]
    os.chdir('/')

print('ok')
