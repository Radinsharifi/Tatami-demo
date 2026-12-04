"""Registry for the "related records" rows on a user's admin change page.

`accounts` may not import coaches/orders/club/… (they all import `accounts`),
so the dependency runs the other way: each app's `admin.py` decorates its own
provider here at admin-autodiscover time. A provider is `fn(user) -> list of
{'label', 'count', 'url'}` rows; the counts are plain queries and the URLs are
that app's changelist filtered by the user's phone (`?q=`), which every one of
those changelists can search.
"""

_providers = []


def register(fn):
	"""Decorator: contribute one provider of related-record rows."""
	_providers.append(fn)
	return fn


def rows_for(user):
	"""All registered rows for one user, in app-registration order."""
	rows = []
	for fn in _providers:
		rows.extend(fn(user))
	return rows
