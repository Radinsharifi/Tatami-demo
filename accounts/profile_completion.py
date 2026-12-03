"""Profile completion, shared across roles without cross-app imports.

The common section is always counted, for every role. On top of it each role
may register one extra section, because `accounts` may not import `coaches`
or `gyms`: those apps will call `register(role, fn)` with their own data later.
A role with no registration (or an unknown one) degrades to the common
section only, so the percentage never crashes and never reaches 0-total.
"""

from .models import User

_COMMON_LABEL = 'اطلاعات پایه'

_registry = {}


def section(label):
	"""Give a section function the Persian label shown in the breakdown."""
	def decorator(fn):
		fn.section_label = label
		return fn
	return decorator


def register(role, fn):
	"""Register the extra section of one role; `fn(user) -> (earned, total)`."""
	_registry[role] = fn


def _common(user):
	# One point per item; `phone_verified` only counts after an OTP login.
	items = (
		bool(user.first_name),
		bool(user.city),
		bool(user.image),
		bool(user.phone_verified),
	)
	return sum(items), len(items)


@section('اطلاعات هنرجو')
def _student(user):
	# A profile row is created lazily on save, so "no row yet" scores zero.
	profile = getattr(user, 'student_profile', None)
	if profile is None:
		return 0, 3
	items = (bool(profile.discipline), bool(profile.level), bool(profile.belt))
	return sum(items), len(items)


register(User.Role.STUDENT, _student)


def _rows(user):
	rows = [(_COMMON_LABEL, *_common(user))]
	fn = _registry.get(user.role)
	if fn is not None:
		label = getattr(fn, 'section_label', None)
		label = label or dict(User.Role.choices).get(user.role, 'اطلاعات ویژه')
		rows.append((label, *fn(user)))
	return rows


def percent(user):
	"""Completion 0–100; 0 when nothing at all is counted."""
	rows = _rows(user)
	total = sum(row_total for _, _, row_total in rows)
	if not total:
		return 0
	earned = sum(row_earned for _, row_earned, _ in rows)
	return int(earned * 100 / total)


def breakdown(user):
	"""`(label, earned, total)` rows for the template."""
	return _rows(user)
