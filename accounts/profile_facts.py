"""Role-specific facts shown on the profile page, without cross-app imports.

Spec P-B03 wants each role's own data on the profile (a coach's experience,
belt and students; a student's coach and club), but `accounts` may not import
`coaches` or `gyms`. Those apps register a facts function per role here,
exactly the way `profile_completion` registers scoring sections: `accounts`
only ever sees `(label, value)` rows.

Several apps may contribute to the same role — a student has both a coach and
a club — so registration appends instead of replacing. The order is therefore
the app order in `INSTALLED_APPS`, which is stable but not something a caller
should depend on; treat the rows as a set with labels.

Contributors return plain strings (or numbers, for `|persian_digits`); they
never format HTML, and a role with no registration simply yields no rows.
"""

_registry = {}


def register(role, fn):
	"""Register one role's facts; `fn(user) -> list[(label, value)]`."""
	_registry.setdefault(role, []).append(fn)


def facts(user):
	"""`(label, value)` rows for this user, in registration order."""
	rows = []
	for fn in _registry.get(user.role, ()):
		rows.extend(fn(user) or [])
	return rows
