from datetime import UTC, datetime

from prs import CLAIM_BODY, active_claimers, claim, is_claim, status

now = datetime(2026, 11, 17, 12, tzinfo=UTC)
claims = [('ann', '2026-11-17T10:00:00Z'), ('bob', '2026-11-16T10:00:00Z'), ('cat', '2026-11-17T09:00:00Z'), ('dev', '2026-11-17T11:00:00Z')]
reviews = [('cat', '2026-11-17T09:30:00Z'), ('ann', '2026-11-17T08:00:00Z')]
# bob stale, cat reviewed since, dev is the author; ann's review predates her claim.
assert active_claimers(claims, reviews, 'dev', now) == ['ann']


def pr(**overrides):
    data = dict(
        me='me', ci='success', decision='APPROVED', mergeable='MERGEABLE',
        open_threads=0, draft=False, rerequested=False, claimed_by=[],
        my_last_review=False,
    )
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
print('ok')
