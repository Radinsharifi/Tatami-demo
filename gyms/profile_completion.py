"""The club section of the profile-completion percentage.

`gyms` may import `accounts` (the dependency is one-way), but `accounts` may
not import `gyms` — so the section is registered with
`accounts.profile_completion` from `GymsConfig.ready()` instead of being
pulled in by `accounts`. Nothing here runs before every model is loaded.

Only the club's own data counts: name, contact, address, pin and opening
hours. The coach and student rosters are membership data, not profile data —
`GymStudent` is still schema-only with no UI — so counting them would push
the percentage out of the owner's hands.
"""
from accounts import profile_completion
from accounts.models import User

_FIELDS = ('name', 'phone', 'address', 'location', 'hours')

_LABELS = {
	'name': 'نام باشگاه',
	'phone': 'تلفن',
	'address': 'نشانی',
	'location': 'موقعیت',
	'hours': 'ساعت کاری',
}


def _gym_missing(user):
	"""The club fields still empty, named for the profile page."""
	gym = user.owned_gyms.first() if user.pk is not None else None
	if gym is None:
		return [_LABELS[name] for name in _FIELDS]
	labels = []
	if not gym.name.strip():
		labels.append(_LABELS['name'])
	if not gym.phone.strip():
		labels.append(_LABELS['phone'])
	if not gym.address.strip():
		labels.append(_LABELS['address'])
	if gym.latitude is None or gym.longitude is None:
		labels.append(_LABELS['location'])
	if not any(
		hour.opens is not None and hour.closes is not None
		for hour in gym.working_hours.all()
		if not hour.is_closed
	):
		labels.append(_LABELS['hours'])
	return labels


@profile_completion.section('اطلاعات باشگاه')
def gym_section(user):
	"""`(earned, total)` over the club's own fields.

	A gym-role account with no club yet scores zero of the same total, so
	"not created" and "created but empty" sit on one scale.
	"""
	gym = user.owned_gyms.first() if user.pk is not None else None
	if gym is None:
		return 0, len(_FIELDS)

	open_hours = any(
		hour.opens is not None and hour.closes is not None
		for hour in gym.working_hours.all()
		if not hour.is_closed
	)
	values = (
		bool(gym.name.strip()),
		bool(gym.phone.strip()),
		bool(gym.address.strip()),
		gym.latitude is not None and gym.longitude is not None,
		open_hours,
	)
	return sum(values), len(_FIELDS)


gym_section.missing = _gym_missing

profile_completion.register(User.Role.GYM, gym_section)
