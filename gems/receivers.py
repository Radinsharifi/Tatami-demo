from django.dispatch import receiver

from accounts.signals import profile_completed
from club.signals import episode_completed
from coaches.signals import student_attached
from orders.models import Payment
from orders.signals import payment_succeeded
from quiz.signals import attempt_completed

from .models import GemReason
from .services import award


@receiver(profile_completed)
def award_profile_completion(sender, user, **kwargs):
	# No reference: the unique (user, reason, '', '') row makes this once-only.
	award(user, GemReason.PROFILE_COMPLETE)


@receiver(episode_completed)
def award_episode_completion(sender, user, episode, **kwargs):
	award(user, GemReason.EPISODE_COMPLETE, ref=episode)


@receiver(student_attached)
def award_invite(sender, link, student, coach, **kwargs):
	"""An invite pays each side separately, from its own admin-editable rule.

	The two rules are seeded at 0, so nothing is paid until the team sets an
	amount. Both entries reference the same CoachStudent row; the ledger's
	unique key is per user and reason, so a replayed redemption is inert.
	"""
	award(student, GemReason.INVITE_STUDENT, ref=link)
	award(coach.user, GemReason.INVITE_COACH, ref=link)


@receiver(payment_succeeded, sender=Payment)
def award_purchase(sender, payment, **kwargs):
	"""Shop orders earn gems; course purchases deliberately do not.

	The order id lives in `payment.metadata`, so this receiver needs no extra
	field on Payment and no import of the club app.
	"""
	order_id = (payment.metadata or {}).get('order_id')
	if not order_id:
		return
	award(
		payment.user,
		GemReason.PURCHASE,
		ref_type='order',
		ref_id=str(order_id),
		base_amount=payment.amount,
	)


@receiver(attempt_completed)
def award_quiz_attempt(sender, user, quiz, attempt, **kwargs):
	"""Finishing an attempt pays; passing it pays again.

	Two separate rules so the team can price "took the test" and "passed the
	test" apart, and cap each one's daily total independently — the accuracy
	bar itself is per quiz (`Quiz.pass_score`), not a gem setting. Both
	entries reference the same QuizAttempt, and the ledger's unique key is
	per user and reason, so re-sending a finished form cannot pay twice.
	An expired attempt never reaches this signal at all.

	The credited total is snapshotted onto `attempt.gems_earned` so the
	result page can show the real number (caps and inactive rules included)
	without `quiz` importing this app. A replay credits nothing, so it
	leaves the stored snapshot untouched.
	"""
	credited = 0
	entry = award(user, GemReason.QUIZ_COMPLETE, ref=attempt)
	if entry is not None:
		credited += entry.amount
	if attempt.passed:
		entry = award(user, GemReason.QUIZ_PASS, ref=attempt)
		if entry is not None:
			credited += entry.amount
	if credited:
		attempt.gems_earned = credited
		attempt.save(update_fields=['gems_earned'])
