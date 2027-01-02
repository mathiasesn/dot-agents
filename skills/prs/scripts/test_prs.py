import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import prs
from prs import (
    CLAIM_BODY,
    active_claimers,
    claim,
    is_claim,
    rerequested_changes,
    status,
)

now = datetime(2026, 11, 17, 12, tzinfo=UTC)
claims = [('ann', '2026-11-17T10:00:00Z'), ('bob', '2026-11-16T10:00:00Z'), ('cat', '2026-11-17T09:00:00Z'), ('dev', '2026-11-17T11:00:00Z')]
reviews = [('cat', '2026-11-17T09:30:00Z'), ('ann', '2026-11-17T08:00:00Z')]
# bob stale, cat reviewed since, dev is the author; ann's review predates her claim.
assert active_claimers(claims, reviews, 'dev', now) == ['ann']


def pr(**overrides):
    data = {
        'me': 'me', 'ci': 'success', 'decision': 'APPROVED', 'mergeable': 'MERGEABLE',
        'open_threads': 0, 'draft': False, 'rerequested': False, 'claimed_by': [],
        'my_last_review': False,
    }
    data.update(overrides)
    return data


# status(): an unapproved PR with green CI is waiting, not mergeable.
assert status(pr(), 'mine') == 'merge'
assert status(pr(decision='REVIEW_REQUIRED'), 'mine') == 'waiting'
assert status(pr(decision='CHANGES_REQUESTED'), 'mine') == 'fix'
assert status(pr(draft=True), 'mine') == 'draft'
assert status(pr(open_threads=1, decision='REVIEW_REQUIRED'), 'mine') == 'respond'
assert status(pr(claimed_by=['other']), 'review') == 'taken'
assert status(pr(my_last_review=True), 'review') == 're-review'


def review(login, state, day):
    return {'author': {'login': login}, 'state': state, 'submittedAt': f'2025-01-{day:02}T00:00:00Z'}


def request(reviewer, day):
    return {'requestedReviewer': reviewer, 'createdAt': f'2025-01-{day:02}T00:00:00Z'}


alice = {'__typename': 'User', 'login': 'alice'}
bob = {'__typename': 'User', 'login': 'bob'}
team = {'__typename': 'Team', 'slug': 'alice', 'organization': {'login': 'example'}}
changes = [review('alice', 'CHANGES_REQUESTED', 2)]
assert not rerequested_changes(changes, [request(bob, 3)], 'me')
assert not rerequested_changes(changes, [request(team, 3)], 'me')
assert not rerequested_changes(changes, [request(None, 3)], 'me')
assert not rerequested_changes(changes, [request({'login': 'alice'}, 3)], 'me')
assert not rerequested_changes(changes, [request({'__typename': 'Bot', 'login': 'alice'}, 3)], 'me')
assert not rerequested_changes(changes, [request(alice, 2)], 'me')
assert rerequested_changes(changes, [request(alice, 3)], 'me')
assert rerequested_changes(changes + [review('bob', 'APPROVED', 4)], [request(alice, 3)], 'me')
assert not rerequested_changes(changes + [review('alice', 'APPROVED', 4)], [request(alice, 3)], 'me')
assert rerequested_changes(changes + [review('alice', 'COMMENTED', 4)], [request(alice, 3)], 'me')
assert not rerequested_changes(changes + [review('bob', 'CHANGES_REQUESTED', 2)], [request(alice, 3)], 'me')
assert rerequested_changes(changes + [review('bob', 'CHANGES_REQUESTED', 2)], [request(alice, 3), request(bob, 3)], 'me')
assert not rerequested_changes([review('me', 'CHANGES_REQUESTED', 2)], [request({'__typename': 'User', 'login': 'me'}, 3)], 'me')

# Exercise the GraphQL-to-status path with realistic user and team event shapes.
node = {
    'number': 1, 'title': 'Example', 'url': 'https://example.invalid/1', 'headRefName': 'branch',
    'isDraft': False, 'createdAt': '2025-01-01T00:00:00Z', 'updatedAt': '2025-01-03T00:00:00Z',
    'additions': 1, 'deletions': 1, 'repository': {'nameWithOwner': 'example/repo'},
    'author': {'login': 'me'}, 'reviewDecision': 'CHANGES_REQUESTED', 'mergeable': 'MERGEABLE',
    'reviewThreads': {'nodes': []}, 'reviews': {'nodes': changes}, 'comments': {'nodes': []},
    'timelineItems': {'nodes': []}, 'myReviews': {'nodes': []},
    'commits': {'nodes': [{'commit': {'statusCheckRollup': {'state': 'SUCCESS'}}}]},
}


def fake_search(cmd, **kwargs):
    if cmd[2] == 'user':
        result = 'me\n'
    else:
        query = next(arg for arg in cmd if arg.startswith('query='))
        assert 'comments(last: 20) { nodes { state author { login } } }' in query
        assert 'requestedReviewer { __typename ... on User { login } }' in query
        assert 'reviews(last: 50) { nodes { author { login } submittedAt state } pageInfo { hasPreviousPage } }' in query
        result = json.dumps({'data': {'search': {'issueCount': 1, 'nodes': [node]}}})
    return subprocess.CompletedProcess(cmd, 0, result, '')


for reviewer, truncated, expected in ((alice, False, 'waiting'), (bob, False, 'fix'), (team, False, 'fix'), (alice, True, 'fix')):
    node['reviews']['pageInfo'] = {'hasPreviousPage': truncated}
    node['timelineItems']['nodes'] = [request(reviewer, 3)]
    output = io.StringIO()
    with patch.object(sys, 'argv', ['prs.py', 'mine', '--json']), patch.object(prs.subprocess, 'run', side_effect=fake_search), contextlib.redirect_stdout(output):
        assert prs.main() == 0
    assert json.loads(output.getvalue())['prs'][0]['status'] == expected

# A reply in my unsent review is no answer: the reviewer can't see it.
node['reviewDecision'] = 'REVIEW_REQUIRED'
alices, ghosts = {'state': 'SUBMITTED', 'author': {'login': 'alice'}}, {'state': 'SUBMITTED', 'author': None}
for before, mine, expected in (([alices], 'PENDING', 'respond'), ([alices], 'SUBMITTED', 'waiting'), ([], 'PENDING', 'waiting'), ([ghosts], 'PENDING', 'respond')):
    node['reviewThreads']['nodes'] = [{'isResolved': False, 'comments': {'nodes': [*before, {'state': mine, 'author': {'login': 'me'}}]}}]
    output = io.StringIO()
    with patch.object(sys, 'argv', ['prs.py', 'mine', '--json']), patch.object(prs.subprocess, 'run', side_effect=fake_search), contextlib.redirect_stdout(output):
        assert prs.main() == 0
    assert json.loads(output.getvalue())['prs'][0]['status'] == expected


class Args:
    mode = 'claim'
    repo = 'o/r'
    number = 1
    force = False


calls = []


def fake_gh(*args, **kwargs):
    calls.append(args)
    if args[:2] == ('api', 'user'):
        return 'me\n'
    if args[1] == '--paginate' and args[2].endswith('/comments'):
        return ''
    if args[1] == 'repos/o/r/pulls/1':
        return '{"author": "other", "state": "open"}'
    if args[1] == '--paginate' and args[2].endswith('/reviews'):
        return ''
    if args[0] == 'api' and args[1] == '-X' and args[2] == 'POST':
        assert CLAIM_BODY in args[5]
        return '{"id": 2, "url": "https://example/2"}'
    raise AssertionError(f'unexpected gh call: {args}')


assert claim(Args(), fake_gh) == 0
assert any(a[0] == 'api' and a[1] == '-X' and a[2] == 'POST' for a in calls)
assert is_claim(CLAIM_BODY, 'MEMBER') and is_claim(CLAIM_BODY, 'COLLABORATOR')
assert not is_claim(CLAIM_BODY, 'NONE') and not is_claim(CLAIM_BODY, None) and not is_claim('hi', 'OWNER')

# Exercise Z-suffix timestamp parsing under Python 3.9, where datetime.fromisoformat('...Z') fails.
py39 = shutil.which('python3.9')
if py39 and subprocess.run([py39, '-V'], capture_output=True, check=False).returncode:
    py39 = None
if not py39 and shutil.which('uv'):
    uv_env = {k: v for k, v in os.environ.items() if k not in ('VIRTUAL_ENV', 'CONDA_PREFIX')}
    py39 = subprocess.run(['uv', 'python', 'find', '--system', '--no-config', '--no-project', '3.9'], capture_output=True, text=True, check=False, env=uv_env).stdout.strip()
if py39:
    script_dir = str(Path(__file__).resolve().parent)
    check_39 = (
        "import sys; from datetime import datetime, timezone; "
        f"sys.path.insert(0, {script_dir!r}); import prs; "
        "assert prs.parse_iso('2026-11-17T10:00:00Z') == datetime(2026, 11, 17, 10, tzinfo=timezone.utc); "
        f"assert prs.active_claimers({claims!r}, {reviews!r}, 'dev', datetime(2026, 11, 17, 12, tzinfo=timezone.utc)) == ['ann']"
    )
    r39 = subprocess.run([py39, '-I', '-B', '-c', check_39], capture_output=True, text=True, check=False)
    assert r39.returncode == 0, f'Python 3.9 check failed: {r39.stderr}'

print('ok')
