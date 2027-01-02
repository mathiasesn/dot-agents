#!/usr/bin/env python3
"""List my open PRs or the open PRs waiting on my review; claim or release a PR for review.

Not `uv run`: uv reads uv.toml and .venv from the current directory, which can hold someone else's files.

Usage:
    prs.py mine    [--repo owner/name | --org name] [--json]
    prs.py review  [--repo owner/name | --org name] [--json]
    prs.py claim   <number> --repo owner/name [--force]
    prs.py release <number> --repo owner/name

`review` covers requests to me and to my teams, skips drafts and my own PRs,
and shows who holds an active claim. A claim is a PR comment carrying the
/review-queue's marker, so both tools see the same claims. It is active for
24 hours or until the claimer submits a review. `claim` exits 4 without posting
if someone else holds an active claim (--force claims anyway); `release`
deletes my claim comments. Needs an authenticated `gh`. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone

UTC = timezone.utc


def parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts[:-1] + '+00:00' if ts.endswith('Z') else ts)

CLAIM_MARKER = '<!-- review-queue:claim -->'
CLAIM_BODY = f'Reviewing this one (claimed with /prs).\n\n{CLAIM_MARKER}'
# Only people with write access can claim; anyone else could hide a PR from the queue.
CLAIM_ASSOCIATIONS = {'OWNER', 'MEMBER', 'COLLABORATOR'}


def is_claim(body: str | None, association: str | None) -> bool:
    return CLAIM_MARKER in (body or '') and association in CLAIM_ASSOCIATIONS
CLAIM_HOURS = 24

QUERY = """
query($q: String!, $me: String!) {
  search(query: $q, type: ISSUE, first: 100) {
    issueCount
    nodes {
      ... on PullRequest {
        number title url headRefName isDraft createdAt updatedAt additions deletions
        repository { nameWithOwner }
        author { login }
        reviewDecision mergeable
        reviewThreads(first: 100) { nodes { isResolved comments(last: 20) { nodes { state author { login } } } } }
        reviews(last: 50) { nodes { author { login } submittedAt state } pageInfo { hasPreviousPage } }
        comments(last: 100) { nodes { author { login } authorAssociation body createdAt } }
        timelineItems(last: 100, itemTypes: [REVIEW_REQUESTED_EVENT]) {
          nodes { ... on ReviewRequestedEvent {
            createdAt
            requestedReviewer { __typename ... on User { login } }
          } }
        }
        myReviews: reviews(author: $me, last: 1) { nodes { state } }
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      }
    }
  }
}
"""


def needs_reply(thread: dict, me: str) -> bool:
    """Someone else spoke last. GitHub also returns my own comments in a review I have not submitted: nobody saw those."""
    seen = [c for c in thread['comments']['nodes'] if c.get('state') != 'PENDING']
    return bool(seen) and (seen[-1]['author'] or {}).get('login') != me


def hours_since(ts: str) -> float:
    return round((datetime.now(UTC) - parse_iso(ts)).total_seconds() / 3600, 1)


def active_claimers(claims: list[tuple[str, str]], reviews: list[tuple[str, str]], author: str, now: datetime) -> list[str]:
    """Logins with a claim (login, createdAt) under 24h old and no review of theirs since. Not the author's."""
    last_review: dict[str, str] = {}
    for login, at in reviews:
        last_review[login] = max(last_review.get(login, ''), at)
    return sorted({
        login for login, at in claims
        if login != author
        and last_review.get(login, '') < at
        and (now - parse_iso(at)).total_seconds() < CLAIM_HOURS * 3600
    })


def rerequested_changes(reviews: list[dict], requests: list[dict], me: str) -> bool:
    """Every outstanding change requester must have a newer individual request."""
    latest: dict[str, tuple[str, str]] = {}
    for review in reviews:
        login = (review.get('author') or {}).get('login')
        at, state = review.get('submittedAt'), review.get('state')
        if not login or login.lower() == me.lower() or not at or state not in ('CHANGES_REQUESTED', 'APPROVED'):
            continue
        login = login.lower()
        if login not in latest or at > latest[login][0]:
            latest[login] = (at, state)
    outstanding = {login: at for login, (at, state) in latest.items() if state == 'CHANGES_REQUESTED'}
    requested: dict[str, str] = {}
    for event in requests:
        if not event:
            continue
        reviewer = event.get('requestedReviewer') or {}
        if reviewer.get('__typename') != 'User':
            continue  # A team request does not identify which member reviewed.
        login, at = reviewer.get('login'), event.get('createdAt')
        if login and at:
            login = login.lower()
            requested[login] = max(requested.get(login, ''), at)
    return bool(outstanding) and all(requested.get(login, '') > at for login, at in outstanding.items())


def claim(a, gh) -> int:
    """Post or delete my claim comment on PR a.number in a.repo."""
    me = gh('api', 'user', '--jq', '.login').strip()
    base = f'repos/{a.repo}/issues/{a.number}'
    comments = [json.loads(line) for line in gh(
        'api', '--paginate', f'{base}/comments', '--jq', '.[] | {id, login: .user.login, body, created_at, association: .author_association}'
    ).splitlines()]
    mine = [c['id'] for c in comments if c['login'] == me and CLAIM_MARKER in (c['body'] or '')]
    claims = [c for c in comments if is_claim(c['body'], c['association'])]
    if a.mode == 'release':
        for cid in mine:
            gh('api', '-X', 'DELETE', f'repos/{a.repo}/issues/comments/{cid}')
        print(json.dumps({'released': mine}))
        return 0
    pr = json.loads(gh('api', f'repos/{a.repo}/pulls/{a.number}', '--jq', '{author: .user.login, state}'))
    if pr['state'] != 'open':
        raise RuntimeError(f'{a.repo}#{a.number} is {pr["state"]}')
    reviews = [json.loads(line) for line in gh(
        'api', '--paginate', f'repos/{a.repo}/pulls/{a.number}/reviews', '--jq', '.[] | {login: .user.login, at: .submitted_at}'
    ).splitlines()]
    others = [
        login for login in active_claimers(
            [(c['login'], c['created_at']) for c in claims],
            [(r['login'], r['at']) for r in reviews if r['at']],
            pr['author'], datetime.now(UTC),
        ) if login != me
    ]
    if others and not a.force:
        print(json.dumps({'claimed_by': others}))
        return 4
    # ponytail: no re-check after posting, so two people claiming in the same second both win.
    posted = json.loads(gh('api', '-X', 'POST', f'{base}/comments', '-f', f'body={CLAIM_BODY}', '--jq', '{id, url: .html_url}'))
    for cid in mine:  # replace my older claim so the 24h restarts
        gh('api', '-X', 'DELETE', f'repos/{a.repo}/issues/comments/{cid}')
    print(json.dumps({**posted, 'claimed_by': others}))
    return 0


def status(pr: dict, mode: str) -> str:
    """One word on what the PR needs next."""
    ci = pr['ci']
    if mode == 'review':
        if set(pr['claimed_by']) - {pr['me']}:
            return 'taken'
        if pr['my_last_review']:
            return 're-review'
        return 'ci-failing' if ci in ('failure', 'error') else 'review'
    if pr['draft']:
        return 'draft'
    if pr['decision'] == 'CHANGES_REQUESTED' and not pr['rerequested']:
        return 'fix'
    if pr['mergeable'] == 'CONFLICTING':
        return 'conflicts'
    if ci in ('failure', 'error'):
        return 'ci-failing'
    if pr['open_threads']:
        return 'respond'
    if pr['decision'] == 'APPROVED' and ci == 'success':
        return 'merge'
    return 'waiting'


ORDER = ['merge', 'fix', 'conflicts', 'ci-failing', 'respond', 're-review', 'review', 'taken', 'waiting', 'draft']


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('mode', choices=['mine', 'review', 'claim', 'release'])
    p.add_argument('number', nargs='?', type=int, help='PR number, for claim and release')
    scope = p.add_mutually_exclusive_group()
    scope.add_argument('--repo')
    scope.add_argument('--org')
    p.add_argument('--json', action='store_true')
    p.add_argument('--assigned', action='store_true', help='mine: PRs assigned to me instead of authored by me')
    p.add_argument('--force', action='store_true', help="claim even if someone else's claim is active")
    a = p.parse_args()
    if a.mode in ('claim', 'release') and not (a.number and a.repo):
        p.error(f'{a.mode} needs a PR number and --repo owner/name')

    q = 'is:pr is:open archived:false '
    if a.mode == 'mine':
        q += 'assignee:@me' if a.assigned else 'author:@me'
    else:
        q += 'review-requested:@me -author:@me draft:false'
    if a.repo:
        q += f' repo:{a.repo}'
    elif a.org:
        q += f' org:{a.org}'

    def gh(*args: str) -> str:
        r = subprocess.run(['gh', *args], capture_output=True, text=True, check=False)
        if r.returncode:
            raise RuntimeError(r.stderr.strip())
        return r.stdout

    if a.mode in ('claim', 'release'):
        try:
            return claim(a, gh)
        except (RuntimeError, OSError, json.JSONDecodeError) as err:
            print(f'error: {err}', file=sys.stderr)
            return 2

    try:
        me = gh('api', 'user', '--jq', '.login').strip()
        data = json.loads(gh('api', 'graphql', '-f', f'query={QUERY}', '-f', f'q={q}', '-f', f'me={me}'))
        if 'errors' in data:
            raise RuntimeError(data['errors'])
        # Search returns nothing, not an error, for a repo/org you can't see.
        if not data['data']['search']['issueCount'] and (a.repo or a.org):
            gh('api', f'repos/{a.repo}' if a.repo else f'orgs/{a.org}', '--jq', '.id')
    except (RuntimeError, OSError, json.JSONDecodeError) as err:
        print(f'error: {err}', file=sys.stderr)
        return 2

    search = data['data']['search']
    rows = []
    for n in search['nodes']:
        if not n:
            continue
        commit = (n['commits']['nodes'] or [{}])[0].get('commit') or {}
        rerequested = not n['reviews'].get('pageInfo', {}).get('hasPreviousPage') and rerequested_changes(
            n['reviews']['nodes'], n['timelineItems']['nodes'], me,
        )
        author = (n['author'] or {}).get('login')
        claimed_by = active_claimers(
            [(c['author']['login'], c['createdAt']) for c in n['comments']['nodes'] if c['author'] and is_claim(c['body'], c.get('authorAssociation'))],
            [(r['author']['login'], r['submittedAt']) for r in n['reviews']['nodes'] if r['author'] and r['submittedAt']],
            author, datetime.now(UTC),
        )
        row = {
            'repo': n['repository']['nameWithOwner'],
            'number': n['number'],
            'title': n['title'],
            'url': n['url'],
            'branch': n['headRefName'],
            'author': author,
            'claimed_by': claimed_by,
            'me': me,
            'draft': n['isDraft'],
            'decision': n['reviewDecision'],
            'mergeable': n['mergeable'],
            'ci': ((commit.get('statusCheckRollup') or {}).get('state') or 'none').lower(),
            # Unresolved threads where someone else spoke last; ones I answered wait on the reviewer.
            'open_threads': sum(
                not t['isResolved'] and needs_reply(t, me)
                for t in n['reviewThreads']['nodes']
            ),
            'rerequested': rerequested,
            'my_last_review': (n['myReviews']['nodes'] or [{}])[0].get('state'),
            'size': n['additions'] + n['deletions'],
            'age_h': hours_since(n['createdAt']),
            'idle_h': hours_since(n['updatedAt']),
        }
        row['status'] = status(row, a.mode)
        rows.append(row)
    # Within a status, oldest first: longest-waiting gets attention first.
    rows.sort(key=lambda r: (ORDER.index(r['status']), -r['age_h']))

    if a.json:
        print(json.dumps({'me': me, 'mode': a.mode, 'total': search['issueCount'], 'prs': rows}, indent=2))
        return 0
    if not rows:
        print('No open PRs.' if a.mode == 'mine' else 'No PRs waiting on your review.')
        return 0
    if search['issueCount'] > len(rows):
        print(f'warning: showing {len(rows)} of {search["issueCount"]}', file=sys.stderr)
    print('| PR | Branch | Status | CI | Decision | Threads | Claimed | Size | Age | Author | Title |')
    print('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
    for r in rows:
        title = r['title'].replace('|', '\\|')
        print(
            f'| [{r["repo"]}#{r["number"]}]({r["url"]}) | `{r["branch"]}` | {r["status"]} | {r["ci"]} '
            f'| {(r["decision"] or "-").lower()} | {r["open_threads"]} | {", ".join(r["claimed_by"]) or "-"} | {r["size"]} '
            f'| {r["age_h"] / 24:.0f}d | {r["author"]} | {title} |'
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
