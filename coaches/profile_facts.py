"""The coach and student facts the profile page shows (spec P-B03).

`coaches` may import `accounts`, but `accounts` may not import `coaches` — so
the rows are registered with `accounts.profile_facts` from
`CoachesConfig.ready()` instead of being pulled in by `accounts`.

The model has no separate "dan" field: `belt` carries the rank text and
`coaching_level` the coaching grade, so both are surfaced as they are rather
than invented here.
"""
from accounts import profile_facts
from accounts.models import User


def _coach(user):
	portfolio = getattr(user, 'portfolio', None)
	if portfolio is None:
		# The page already says "پورتفولیو ثبت نشده"; a table of dashes
		# would only repeat it.
		return []
	gym_name = portfolio.gym.name if portfolio.gym_id else '—'
	return [
		('وضعیت تأیید', portfolio.get_status_display()),
		('سابقهٔ مربیگری', f'{portfolio.years_experience} سال'),
		('سطح مربیگری', portfolio.coaching_level or '—'),
		('کمربند و درجه', portfolio.belt or '—'),
		('باشگاه', gym_name),
		# Counted from the roster relation, so it follows the invite flow.
		('تعداد هنرجو', portfolio.students.count()),
	]


def _student(user):
	# A student's coach exists only through a redeemed invite code; there is
	# no other way to acquire one, so an empty list is the honest answer.
	names = [
		link.coach.display_name
		for link in user.coach_links.select_related('coach')
		if link.coach.display_name
	]
	if not names:
		return []
	return [('مربی', '، '.join(names))]


profile_facts.register(User.Role.COACH, _coach)
profile_facts.register(User.Role.STUDENT, _student)
