from datetime import UTC, datetime
from prs import active_claimers

now = datetime(2026, 11, 17, 12, tzinfo=UTC)
claims = [('ann', '2026-11-17T10:00:00Z'), ('bob', '2026-11-16T10:00:00Z'), ('cat', '2026-11-17T09:00:00Z'), ('dev', '2026-11-17T11:00:00Z')]
reviews = [('cat', '2026-11-17T09:30:00Z'), ('ann', '2026-11-17T08:00:00Z')]
# bob stale, cat reviewed since, dev is the author; ann's review predates her claim.
assert active_claimers(claims, reviews, 'dev', now) == ['ann']
print('ok')
