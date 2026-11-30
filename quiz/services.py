import random
from datetime import timedelta

from django.utils import timezone

from .models import QuizAttempt


def servable_questions(quiz):
	"""Every question of `quiz` that can actually be answered.

	A question needs at least two choices and at least one of them marked
	correct. Both rules are enforced when choices are saved, but data can
	still arrive half-built (a question added inline gets its choices
	later, or an operator unmarks the right answer), so the rules are
	checked again here. A question that fails is skipped rather than shown
	unanswerable.
	"""
	questions = list(quiz.questions.prefetch_related('choices').order_by('order', 'id'))
	return [question for question in questions if _is_servable(question)]


def _is_servable(question):
	choices = list(question.choices.all())
	return len(choices) >= 2 and any(choice.is_correct for choice in choices)


def presented_count(quiz):
	"""How many questions a new attempt would draw — for the detail page."""
	total = len(servable_questions(quiz))
	if quiz.question_count and quiz.question_count < total:
		return quiz.question_count
	return total


def sample_question_ids(quiz):
	"""Draw the question set for a fresh attempt.

	`question_count` is a cap, not a promise: draw the smaller of it and
	what is actually servable, so a quiz never starts with fewer questions
	than the admin asked for and never blocks because the pool is short.
	"""
	questions = servable_questions(quiz)
	if quiz.question_count and quiz.question_count < len(questions):
		questions = random.sample(questions, quiz.question_count)
	return [question.pk for question in questions]


def presented(attempt):
	"""The questions this attempt shows, in the order they were drawn.

	Re-checked on every read against the frozen `question_ids`: a question
	deleted or broken after the start disappears instead of being graded,
	and a question that was never part of this attempt can never appear.
	"""
	usable = {question.pk: question for question in servable_questions(attempt.quiz)}
	return [usable[pid] for pid in attempt.question_ids if pid in usable]


def collect_answers(post):
	"""Pull the `answer_<question>` radios out of a POST body as integers.

	Parsing happens here and validation in `grade()`: anything that is not
	an integer pair is dropped on the way in, so malformed input can never
	reach the scoring loop.
	"""
	submitted = {}
	for key in post:
		if not key.startswith('answer_'):
			continue
		try:
			submitted[int(key[len('answer_'):])] = int(post[key])
		except (TypeError, ValueError):
			continue
	return submitted


def grade(attempt, submitted):
	"""Score one submission into the attempt, without saving it.

	`submitted` is untrusted: a pair only counts when the choice belongs to
	a question this attempt actually presented, so a crafted request can
	never answer somebody else's question or pick an option that was not
	offered. Unanswered questions count as wrong.
	"""
	questions = presented(attempt)
	answers = {}
	correct = 0
	for question in questions:
		choice = _choice_for(question, submitted.get(question.pk))
		if choice is None:
			continue
		answers[str(question.pk)] = choice.pk
		if choice.is_correct:
			correct += 1

	total = len(questions)
	attempt.answers = answers
	attempt.correct_count = correct
	attempt.total = total
	# Rounded half up, so 2/3 reads 67 rather than 66.
	attempt.score = int(correct * 100 / total + 0.5) if total else 0
	return attempt


def _choice_for(question, choice_id):
	if choice_id is None:
		return None
	for choice in question.choices.all():
		if choice.pk == choice_id:
			return choice
	return None


def deadline_of(attempt, quiz):
	"""The wall-clock moment the attempt stops being submittable.

	`None` means the quiz sets no limit — the common case, since the field
	is optional.
	"""
	if not quiz.time_limit_minutes:
		return None
	return attempt.created_at + timedelta(minutes=quiz.time_limit_minutes)


def is_overdue(attempt, quiz):
	deadline = deadline_of(attempt, quiz)
	return deadline is not None and timezone.now() > deadline


def void(attempt):
	"""Close an attempt without grading it: zero score, nothing awarded.

	Used when a submission arrives after the deadline and when every drawn
	question has since been deleted. The answers are dropped rather than
	scored, because a deadline that grades late work is not a deadline,
	and a zero is the only score that makes the limit mean something.
	"""
	attempt.status = QuizAttempt.Status.EXPIRED
	attempt.completed_at = timezone.now()
	attempt.answers = {}
	attempt.correct_count = 0
	attempt.total = len(attempt.question_ids)
	attempt.score = 0
	attempt.save(
		update_fields=['status', 'completed_at', 'answers', 'correct_count', 'total', 'score'],
	)
	return attempt
