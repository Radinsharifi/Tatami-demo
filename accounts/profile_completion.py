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
	items = (
		bool(user.first_name),
		bool(user.city),
		bool(user.image),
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


def _student_missing(user):
	"""The student fields still empty, named for the profile page."""
	profile = getattr(user, 'student_profile', None)
	labels = []
	for name, label in (('discipline', 'رشته'), ('level', 'سطح'), ('belt', 'کمربند')):
		value = getattr(profile, name, None) if profile is not None else None
		if isinstance(value, str):
			value = value.strip()
		if not value:
			labels.append(label)
	return labels


_student.missing = _student_missing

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


def missing(user):
	"""Persian names of the individual fields still empty (P-F01).

	The section functions count `(earned, total)` pairs, so naming the
	actual field needs each section's companion: a registered function may
	expose a `.missing(user) -> [label]` attribute, and the common fields
	are named here. Everything degrades to an empty list, never a crash.
	"""
	labels = []
	if not user.first_name:
		labels.append('نام')
	if not user.city:
		labels.append('شهر')
	if not user.image:
		labels.append('تصویر')
	fn = _registry.get(user.role)
	companion = getattr(fn, 'missing', None)
	if companion is not None:
		labels.extend(companion(user))
	return labels
