"""The coach section of the profile-completion percentage.

`coaches` may import `accounts` (the dependency is one-way), but `accounts`
may not import `coaches` — so the section is registered with
`accounts.profile_completion` from `CoachesConfig.ready()` instead of being
pulled in by `accounts`. Nothing here runs before every model is loaded.

Only fields the coach fills in the editor themselves count: approval status
and student count belong to the team and to the roster, so a coach can never
"complete" them by editing, and counting them would push the percentage out
of the coach's hands.
"""
from accounts import profile_completion
from accounts.models import User

# Mirrors the editable fields of `CoachPortfolioForm`, in display order.
_FIELDS = (
	'display_name',
	'headline',
	'biography',
	'avatar',
	'coaching_level',
	'specializations',
	'years_experience',
	'belt',
	'certificate_details',
	'certificate_document',
)

# Persian names for the same fields, for the "what's still missing" list.
_LABELS = {
	'display_name': 'نام نمایشی',
	'headline': 'عنوان',
	'biography': 'بیوگرافی',
	'avatar': 'تصویر',
	'coaching_level': 'سطح مربیگری',
	'specializations': 'تخصص‌ها',
	'years_experience': 'سابقه',
	'belt': 'کمربند',
	'certificate_details': 'جزئیات مدرک',
	'certificate_document': 'مدرک',
}


def _coach_missing(user):
	"""The coach fields still empty, named for the profile page."""
	portfolio = getattr(user, 'portfolio', None)
	labels = []
	for name in _FIELDS:
		value = getattr(portfolio, name, None) if portfolio is not None else None
		if isinstance(value, str):
			value = value.strip()
		if not value:
			labels.append(_LABELS[name])
	return labels


@profile_completion.section('اطلاعات مربی')
def coach_section(user):
	"""`(earned, total)` over the coach editor's fields.

	A missing portfolio scores zero of the same total, so a coach who has
	not started yet and one who has filled everything sit on one scale.
	"""
	portfolio = getattr(user, 'portfolio', None)
	values = []
	for name in _FIELDS:
		value = getattr(portfolio, name, None) if portfolio is not None else None
		if isinstance(value, str):
			value = value.strip()
		# `years_experience` defaults to 0 (empty), FileFields are falsy
		# when unset, and CharFields are falsy once stripped.
		values.append(bool(value))
	return sum(values), len(_FIELDS)


coach_section.missing = _coach_missing

profile_completion.register(User.Role.COACH, coach_section)
