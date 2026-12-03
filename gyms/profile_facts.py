"""The club and student facts the profile page shows (spec P-B03).

`gyms` may import `accounts`, but `accounts` may not import `gyms` — so the
rows are registered with `accounts.profile_facts` from `GymsConfig.ready()`.
"""
from accounts import profile_facts
from accounts.models import User


def _gym(user):
	gym = user.owned_gyms.first()
	if gym is None:
		# The page already says "باشگاه ثبت نشده"; no rows to add.
		return []

	open_days = sum(
		1
		for hour in gym.working_hours.all()
		if not hour.is_closed and hour.opens and hour.closes
	)
	if gym.latitude is not None and gym.longitude is not None:
		# Six places is what the Neshan deep link uses; the stored value
		# keeps full double precision for the API.
		location = f'{float(gym.latitude):.6f}, {float(gym.longitude):.6f}'
	else:
		location = '—'

	return [
		('تلفن باشگاه', gym.phone or '—'),
		('نشانی', gym.address or '—'),
		('موقعیت', location),
		('ساعات کاری', f'{open_days} روز باز' if open_days else '—'),
		# Linked accounts only: a text placeholder has no account behind it,
		# so counting it would overstate the roster.
		('تعداد مربیان', gym.coaches.count()),
		('تعداد هنرجویان', gym.student_links.count()),
	]


def _student(user):
	names = [
		membership.gym.name
		for membership in user.gym_memberships.select_related('gym')
		if membership.gym.name
	]
	if not names:
		return []
	return [('باشگاه', '، '.join(names))]


profile_facts.register(User.Role.GYM, _gym)
profile_facts.register(User.Role.STUDENT, _student)
