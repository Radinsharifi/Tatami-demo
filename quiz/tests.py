from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from gems.models import GemReason, GemRule, GemTransaction

from . import services
from .models import Choice, Question, Quiz, QuizAttempt, QuizCategory


def make_user(phone='09120000050'):
	return get_user_model().objects.create_user(
		phone=phone,
		role='student',
		is_profile_complete=True,
	)


def make_category(slug='nutrition', **overrides):
	defaults = {'name': 'تغذیه', 'slug': slug, 'is_active': True}
	defaults.update(overrides)
	return QuizCategory.objects.create(**defaults)


def make_quiz(**overrides):
	defaults = {
		'title': 'آزمون تغذیه',
		'slug': 'nutrition-quiz',
		'description': 'چند پرسش کوتاه دربارهٔ تغذیه.',
		'pass_score': 60,
		'status': Quiz.Status.PUBLISHED,
	}
	defaults.update(overrides)
	return Quiz.objects.create(**defaults)


def add_question(quiz, text='سوال اول؟', order=1, *, correct=2):
	"""A question with two choices, `correct` (1-based) marking the right one.

	`correct=0` builds a question with no right answer — the shape that must
	never reach a user.
	"""
	question = Question.objects.create(quiz=quiz, text=text, order=order)
	for index in range(2):
		Choice.objects.create(
			question=question,
			text=f'گزینه {index + 1}',
			is_correct=(index + 1 == correct),
			order=index + 1,
		)
	return question


def set_rule(reason, amount=5, daily_limit=0, is_active=True):
	"""Put one gem rule in a known state; the seed migration already made rows."""
	return GemRule.objects.update_or_create(
		reason=reason,
		defaults={
			'amount': amount,
			'is_percentage': False,
			'daily_limit': daily_limit,
			'is_active': is_active,
		},
	)[0]


class QuizModelTests(TestCase):
	def test_pass_score_must_be_a_percentage(self):
		quiz = make_quiz(pass_score=0)

		with self.assertRaises(ValidationError):
			quiz.full_clean()

	def test_category_slug_is_required(self):
		with self.assertRaises(ValidationError):
			QuizCategory(name='دستهٔ بی‌اسلاگ').full_clean()

	def test_deleting_a_category_keeps_its_quizzes(self):
		category = make_category()
		quiz = make_quiz(category=category)

		category.delete()

		quiz.refresh_from_db()
		self.assertIsNone(quiz.category)

	def test_only_a_finished_attempt_at_or_above_the_mark_has_passed(self):
		user = make_user()
		quiz = make_quiz(pass_score=60)
		attempt = QuizAttempt(
			user=user,
			quiz=quiz,
			status=QuizAttempt.Status.COMPLETED,
			score=60,
		)

		self.assertTrue(attempt.passed)

		attempt.score = 59
		self.assertFalse(attempt.passed)

		attempt.score = 60
		attempt.status = QuizAttempt.Status.EXPIRED
		self.assertFalse(attempt.passed)


class QuestionServingTests(TestCase):
	def setUp(self):
		self.quiz = make_quiz()

	def test_a_question_needs_two_choices_and_a_right_one(self):
		answerable = add_question(self.quiz, 'قابل پاسخ؟', order=1)

		single = Question.objects.create(quiz=self.quiz, text='تک‌گزینه؟', order=2)
		Choice.objects.create(question=single, text='تنها گزینه', is_correct=True)

		add_question(self.quiz, 'بی‌جواب؟', order=3, correct=0)

		self.assertEqual(
			[question.pk for question in services.servable_questions(self.quiz)],
			[answerable.pk],
		)

	def test_question_count_caps_the_draw(self):
		for index in range(5):
			add_question(self.quiz, f'سوال {index}', order=index + 1)
		self.quiz.question_count = 2
		self.quiz.save()

		self.assertEqual(len(services.sample_question_ids(self.quiz)), 2)

	def test_a_draw_capped_above_the_pool_returns_everything(self):
		add_question(self.quiz, 'تنها سوال', order=1)
		self.quiz.question_count = 10
		self.quiz.save()

		self.assertEqual(len(services.sample_question_ids(self.quiz)), 1)

	def test_presented_follows_the_frozen_order_and_drops_deleted_questions(self):
		first = add_question(self.quiz, 'اول', order=1)
		second = add_question(self.quiz, 'دوم', order=2)
		attempt = QuizAttempt(
			user=make_user(),
			quiz=self.quiz,
			question_ids=[second.pk, first.pk],
		)

		self.assertEqual(
			[question.pk for question in services.presented(attempt)],
			[second.pk, first.pk],
		)

		second.delete()

		self.assertEqual(
			[question.pk for question in services.presented(attempt)],
			[first.pk],
		)

	def test_collect_answers_drops_anything_that_is_not_an_integer_pair(self):
		self.assertEqual(
			services.collect_answers({'answer_x': 'y', 'answer_1': 'nope', 'answer_2': '3'}),
			{2: 3},
		)


class DirectoryTests(TestCase):
	def setUp(self):
		self.published = make_quiz()
		self.draft = make_quiz(
			title='پیش‌نویس',
			slug='draft-quiz',
			status=Quiz.Status.DRAFT,
		)

	def test_list_renders_its_template(self):
		response = self.client.get(reverse('quiz:list'))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'quiz/list.html')

	def test_only_published_quizzes_are_listed(self):
		response = self.client.get(reverse('quiz:list'))

		self.assertContains(response, reverse('quiz:detail', args=[self.published.slug]))
		self.assertNotContains(response, reverse('quiz:detail', args=[self.draft.slug]))

	def test_a_category_narrows_the_list(self):
		category = make_category()
		self.published.category = category
		self.published.save()
		other = make_quiz(title='دیگر', slug='other-quiz')

		response = self.client.get(reverse('quiz:list') + '?category=nutrition')

		self.assertContains(response, reverse('quiz:detail', args=[self.published.slug]))
		self.assertNotContains(response, reverse('quiz:detail', args=[other.slug]))

	def test_an_unknown_category_shows_the_empty_state(self):
		response = self.client.get(reverse('quiz:list') + '?category=nope')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(list(response.context['page'].object_list), [])
		self.assertContains(response, 'در این دسته‌بندی فعلاً آزمون منتشرشده‌ای وجود ندارد.')

	def test_a_site_with_nothing_published_shows_the_empty_state(self):
		self.published.delete()
		self.draft.delete()

		response = self.client.get(reverse('quiz:list'))

		self.assertContains(response, 'هنوز آزمون منتشرشده‌ای ثبت نشده است.')

	def test_only_active_categories_behind_a_published_quiz_become_chips(self):
		make_category(slug='shown', name='نمایش‌داده‌شده')
		make_category(slug='hidden', name='پنهان', is_active=False)
		make_category(slug='empty', name='خالی')
		Quiz.objects.create(
			title='دیگر',
			slug='other-2',
			category=QuizCategory.objects.get(slug='shown'),
			status=Quiz.Status.PUBLISHED,
		)
		Quiz.objects.create(
			title='سوم',
			slug='third',
			category=QuizCategory.objects.get(slug='hidden'),
			status=Quiz.Status.PUBLISHED,
		)

		response = self.client.get(reverse('quiz:list'))

		slugs = [category.slug for category in response.context['categories']]
		self.assertIn('shown', slugs)
		self.assertNotIn('hidden', slugs)
		self.assertNotIn('empty', slugs)
		self.assertContains(response, 'نمایش‌داده‌شده')

	def test_a_search_narrows_the_list(self):
		other = make_quiz(title='آزمون کشش', slug='stretch-quiz')

		response = self.client.get(reverse('quiz:list'), {'q': 'کشش'})

		self.assertContains(response, reverse('quiz:detail', args=[other.slug]))
		self.assertNotContains(response, reverse('quiz:detail', args=[self.published.slug]))

	def test_a_search_with_no_match_shows_the_empty_state_not_a_404(self):
		response = self.client.get(reverse('quiz:list'), {'q': 'وجود ندارد'})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'آزمونی با این عبارت پیدا نشد')

	def test_the_search_input_renders_and_keeps_the_active_category(self):
		self.published.category = make_category()
		self.published.save()

		response = self.client.get(reverse('quiz:list') + '?category=nutrition&q=تغذیه')

		self.assertContains(response, 'name="q"')
		self.assertContains(response, 'value="تغذیه"')
		self.assertContains(response, 'name="category"')
		self.assertContains(response, reverse('quiz:detail', args=[self.published.slug]))


class DetailTests(TestCase):
	def setUp(self):
		self.quiz = make_quiz()

	def test_detail_renders_its_template(self):
		response = self.client.get(reverse('quiz:detail', args=[self.quiz.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'quiz/detail.html')

	def test_draft_quizzes_are_not_public(self):
		draft = make_quiz(
			title='پیش‌نویس',
			slug='draft-quiz',
			status=Quiz.Status.DRAFT,
		)

		response = self.client.get(reverse('quiz:detail', args=[draft.slug]))

		self.assertEqual(response.status_code, 404)

	def test_guests_get_a_login_link_instead_of_a_start_button(self):
		response = self.client.get(reverse('quiz:detail', args=[self.quiz.slug]))

		self.assertContains(response, reverse('phone_auth:login'))
		self.assertNotContains(response, reverse('quiz:start', args=[self.quiz.slug]))

	def test_signed_in_visitors_get_the_start_form(self):
		self.client.force_login(make_user())

		response = self.client.get(reverse('quiz:detail', args=[self.quiz.slug]))

		self.assertContains(response, reverse('quiz:start', args=[self.quiz.slug]))

	def test_a_live_attempt_offers_to_continue(self):
		user = make_user()
		self.client.force_login(user)
		QuizAttempt.objects.create(user=user, quiz=self.quiz, question_ids=[1])

		response = self.client.get(reverse('quiz:detail', args=[self.quiz.slug]))

		self.assertContains(response, reverse('quiz:take', args=[self.quiz.slug]))
		self.assertNotContains(response, reverse('quiz:start', args=[self.quiz.slug]))


class StartAndTakeTests(TestCase):
	def setUp(self):
		self.quiz = make_quiz()
		self.question = add_question(self.quiz)
		self.user = make_user()
		self.client.force_login(self.user)

	def test_start_requires_login(self):
		self.client.logout()

		response = self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		self.assertEqual(response.status_code, 302)
		self.assertIn('login', response.url)

	def test_start_creates_one_attempt_holding_the_drawn_questions(self):
		response = self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		self.assertEqual(response.status_code, 302)
		attempt = QuizAttempt.objects.get(user=self.user, quiz=self.quiz)
		self.assertEqual(attempt.status, QuizAttempt.Status.IN_PROGRESS)
		self.assertEqual(attempt.question_ids, [self.question.pk])

	def test_starting_twice_keeps_a_single_live_attempt(self):
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		self.assertEqual(
			QuizAttempt.objects.filter(user=self.user, quiz=self.quiz).count(),
			1,
		)

	def test_take_renders_the_drawn_questions(self):
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		response = self.client.get(reverse('quiz:take', args=[self.quiz.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'quiz/take.html')
		self.assertContains(response, self.question.text)
		self.assertContains(response, f'name="answer_{self.question.pk}"')

	def test_the_take_page_never_marks_the_right_answer(self):
		"""No reveal before the attempt is finished: no correct-choice marker,
		no pre-selected radio, nothing the learner could read off the page."""
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		response = self.client.get(reverse('quiz:take', args=[self.quiz.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'name="answer_' + str(self.question.pk) + '"')
		self.assertEqual(response.content.count(b'type="radio"'), 2)
		self.assertNotContains(response, 'checked')
		self.assertNotContains(response, 'is_correct')

	def test_taking_without_an_attempt_returns_to_the_quiz_page(self):
		response = self.client.get(reverse('quiz:take', args=[self.quiz.slug]))

		self.assertRedirects(response, reverse('quiz:detail', args=[self.quiz.slug]))

	def test_a_quiz_with_no_usable_question_refuses_to_start(self):
		self.question.delete()

		response = self.client.post(reverse('quiz:start', args=[self.quiz.slug]))

		self.assertRedirects(response, reverse('quiz:detail', args=[self.quiz.slug]))
		self.assertFalse(QuizAttempt.objects.exists())

	def test_draft_quizzes_cannot_be_started(self):
		draft = make_quiz(
			title='پیش‌نویس',
			slug='draft-quiz',
			status=Quiz.Status.DRAFT,
		)
		add_question(draft)

		response = self.client.post(reverse('quiz:start', args=[draft.slug]))

		self.assertEqual(response.status_code, 404)


class SubmitTests(TestCase):
	def setUp(self):
		self.quiz = make_quiz()
		self.question = add_question(self.quiz)
		self.user = make_user()
		self.client.force_login(self.user)
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		self.attempt = QuizAttempt.objects.get(user=self.user, quiz=self.quiz)

	def _post(self, mapping=None):
		return self.client.post(
			reverse('quiz:submit', args=[self.quiz.slug]),
			mapping if mapping is not None else {},
		)

	def test_a_correct_answer_scores_full_marks(self):
		correct = self.question.choices.get(is_correct=True)

		response = self._post({f'answer_{self.question.pk}': correct.pk})

		self.attempt.refresh_from_db()
		self.assertEqual(self.attempt.status, QuizAttempt.Status.COMPLETED)
		self.assertEqual(self.attempt.correct_count, 1)
		self.assertEqual(self.attempt.total, 1)
		self.assertEqual(self.attempt.score, 100)
		self.assertRedirects(response, reverse('quiz:result', args=[self.attempt.pk]))

	def test_a_wrong_answer_scores_zero(self):
		wrong = self.question.choices.get(is_correct=False)

		self._post({f'answer_{self.question.pk}': wrong.pk})

		self.attempt.refresh_from_db()
		self.assertEqual(self.attempt.correct_count, 0)
		self.assertEqual(self.attempt.score, 0)

	def test_an_unanswered_question_counts_as_wrong(self):
		self._post({})

		self.attempt.refresh_from_db()
		self.assertEqual(self.attempt.total, 1)
		self.assertEqual(self.attempt.answers, {})
		self.assertEqual(self.attempt.score, 0)

	def test_a_choice_from_a_question_outside_the_draw_is_ignored(self):
		# Built after the attempt started, so it is not in the frozen draw;
		# picking it must not answer the question that *is* in the draw.
		outside = add_question(self.quiz, 'بیرون از قرعه؟', order=2)
		offered = outside.choices.get(is_correct=True)

		self._post({f'answer_{self.question.pk}': offered.pk})

		self.attempt.refresh_from_db()
		self.assertEqual(self.attempt.answers, {})
		self.assertEqual(self.attempt.score, 0)

	def test_sending_the_form_twice_keeps_one_result(self):
		correct = self.question.choices.get(is_correct=True)
		self._post({f'answer_{self.question.pk}': correct.pk})

		second = self._post({f'answer_{self.question.pk}': correct.pk})

		self.assertEqual(
			QuizAttempt.objects.filter(user=self.user, quiz=self.quiz).count(),
			1,
		)
		self.attempt.refresh_from_db()
		self.assertEqual(self.attempt.score, 100)
		self.assertRedirects(second, reverse('quiz:result', args=[self.attempt.pk]))

	def test_submitting_without_an_attempt_returns_to_the_quiz_page(self):
		self.attempt.delete()

		response = self._post({})

		self.assertRedirects(response, reverse('quiz:detail', args=[self.quiz.slug]))

	def test_submitting_requires_login(self):
		self.client.logout()

		response = self._post({})

		self.assertEqual(response.status_code, 302)
		self.assertIn('login', response.url)


class DeadlineTests(TestCase):
	def setUp(self):
		self.user = make_user()
		self.client.force_login(self.user)

	def _start(self, **overrides):
		quiz = make_quiz(**overrides)
		add_question(quiz)
		self.client.post(reverse('quiz:start', args=[quiz.slug]))
		return quiz, QuizAttempt.objects.get(user=self.user, quiz=quiz)

	def _age(self, attempt, minutes):
		QuizAttempt.objects.filter(pk=attempt.pk).update(
			created_at=timezone.now() - timedelta(minutes=minutes),
		)
		attempt.refresh_from_db()

	def _submit_answer(self, quiz, correct=True):
		question = quiz.questions.get()
		choice = question.choices.get(is_correct=correct)
		self.client.post(
			reverse('quiz:submit', args=[quiz.slug]),
			{f'answer_{question.pk}': choice.pk},
		)

	def test_a_submission_past_the_deadline_is_voided(self):
		quiz, attempt = self._start(time_limit_minutes=10)
		self._age(attempt, 11)

		self._submit_answer(quiz)

		attempt.refresh_from_db()
		self.assertEqual(attempt.status, QuizAttempt.Status.EXPIRED)
		self.assertEqual(attempt.score, 0)
		self.assertEqual(attempt.answers, {})

	def test_opening_a_timed_attempt_past_its_deadline_voids_it(self):
		quiz, attempt = self._start(time_limit_minutes=10)
		self._age(attempt, 11)

		response = self.client.get(reverse('quiz:take', args=[quiz.slug]))

		attempt.refresh_from_db()
		self.assertEqual(attempt.status, QuizAttempt.Status.EXPIRED)
		self.assertRedirects(response, reverse('quiz:result', args=[attempt.pk]))

	def test_a_submission_inside_the_deadline_is_graded_normally(self):
		quiz, attempt = self._start(time_limit_minutes=10)
		self._age(attempt, 3)

		self._submit_answer(quiz)

		attempt.refresh_from_db()
		self.assertEqual(attempt.status, QuizAttempt.Status.COMPLETED)
		self.assertEqual(attempt.score, 100)

	def test_a_quiz_without_a_time_limit_never_expires(self):
		quiz, attempt = self._start(time_limit_minutes=None)
		self._age(attempt, 60 * 24 * 30)

		self._submit_answer(quiz)

		attempt.refresh_from_db()
		self.assertEqual(attempt.status, QuizAttempt.Status.COMPLETED)

	def test_a_voided_attempt_frees_the_quiz_for_a_fresh_start(self):
		quiz, attempt = self._start(time_limit_minutes=10)
		self._age(attempt, 11)
		self._submit_answer(quiz)

		self.client.post(reverse('quiz:start', args=[quiz.slug]))

		self.assertEqual(
			QuizAttempt.objects.filter(user=self.user, quiz=quiz).count(),
			2,
		)


class ResultTests(TestCase):
	def setUp(self):
		self.user = make_user()
		self.other = make_user(phone='09120000051')
		self.quiz = make_quiz()
		self.question = add_question(self.quiz, 'سوال توضیح‌دار؟')
		self.question.explanation = 'چون این‌طور است.'
		self.question.save()

	def _finish(self, user, correct=True):
		self.client.force_login(user)
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		choice = self.question.choices.get(is_correct=correct)
		self.client.post(
			reverse('quiz:submit', args=[self.quiz.slug]),
			{f'answer_{self.question.pk}': choice.pk},
		)
		return QuizAttempt.objects.get(user=user, quiz=self.quiz)

	def test_result_renders_its_template(self):
		attempt = self._finish(self.user)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'quiz/result.html')

	def test_only_the_owner_can_open_a_result(self):
		attempt = self._finish(self.user)
		self.client.force_login(self.other)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertEqual(response.status_code, 404)

	def test_an_unfinished_attempt_has_no_result_page(self):
		self.client.force_login(self.user)
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		attempt = QuizAttempt.objects.get(user=self.user, quiz=self.quiz)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertEqual(response.status_code, 404)

	def test_correct_answers_and_the_explanation_are_revealed_when_allowed(self):
		attempt = self._finish(self.user, correct=True)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertContains(response, 'بازبینی پاسخ‌ها')
		self.assertContains(response, self.question.text)
		self.assertContains(response, 'چون این‌طور است.')
		self.assertContains(response, 'قبول')

	def test_answers_stay_hidden_when_the_quiz_forbids_a_reveal(self):
		self.quiz.show_correct_answers = False
		self.quiz.save()
		attempt = self._finish(self.user, correct=True)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertNotContains(response, 'بازبینی پاسخ‌ها')
		self.assertNotContains(response, self.question.text)
		self.assertContains(response, 'غیرفعال است')

	def test_a_failed_attempt_is_labelled(self):
		attempt = self._finish(self.user, correct=False)

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertContains(response, 'مردود')
		self.assertContains(response, 'نمرهٔ شما')

	def test_an_expired_attempt_explains_itself(self):
		self.quiz.time_limit_minutes = 10
		self.quiz.save()
		self.client.force_login(self.user)
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		attempt = QuizAttempt.objects.get(user=self.user, quiz=self.quiz)
		QuizAttempt.objects.filter(pk=attempt.pk).update(
			created_at=timezone.now() - timedelta(minutes=11),
		)
		self.client.post(reverse('quiz:submit', args=[self.quiz.slug]), {})
		attempt.refresh_from_db()

		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'مهلت تمام شده')
		self.assertContains(response, 'نمرهٔ صفر')


class HistoryTests(TestCase):
	def setUp(self):
		self.user = make_user()
		self.client.force_login(self.user)

	def test_history_renders_its_template(self):
		response = self.client.get(reverse('quiz:history'))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'quiz/history.html')

	def test_history_is_empty_until_something_is_finished(self):
		response = self.client.get(reverse('quiz:history'))

		self.assertContains(response, 'هنوز آزمونی تمام نکرده‌اید')

	def test_history_lists_only_this_account(self):
		quiz = make_quiz()
		QuizAttempt.objects.create(
			user=self.user,
			quiz=quiz,
			status=QuizAttempt.Status.COMPLETED,
			correct_count=1,
			total=1,
			score=100,
		)
		QuizAttempt.objects.create(
			user=make_user(phone='09120000052'),
			quiz=quiz,
			status=QuizAttempt.Status.COMPLETED,
			total=1,
			score=0,
		)

		response = self.client.get(reverse('quiz:history'))

		self.assertEqual(len(response.context['page'].object_list), 1)

	def test_history_requires_login(self):
		self.client.logout()

		response = self.client.get(reverse('quiz:history'))

		self.assertEqual(response.status_code, 302)
		self.assertIn('login', response.url)


class GemAwardTests(TestCase):
	def setUp(self):
		self.user = make_user()
		self.client.force_login(self.user)
		self.quiz = make_quiz()
		self.question = add_question(self.quiz)

	def _finish(self, correct=True):
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		# The live attempt is unique by construction, so it survives a retake.
		attempt = QuizAttempt.objects.get(
			user=self.user,
			quiz=self.quiz,
			status=QuizAttempt.Status.IN_PROGRESS,
		)
		choice = self.question.choices.get(is_correct=correct)
		self.client.post(
			reverse('quiz:submit', args=[self.quiz.slug]),
			{f'answer_{self.question.pk}': choice.pk},
		)
		attempt.refresh_from_db()
		return attempt

	def _gems(self, reason):
		total = GemTransaction.objects.filter(
			user=self.user,
			reason=reason,
		).aggregate(total=Sum('amount'))['total']
		return total or 0

	def test_passing_pays_both_rules(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)

		attempt = self._finish(correct=True)

		self.assertTrue(attempt.passed)
		self.assertEqual(self._gems(GemReason.QUIZ_COMPLETE), 5)
		self.assertEqual(self._gems(GemReason.QUIZ_PASS), 10)

	def test_failing_pays_only_for_finishing(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)

		attempt = self._finish(correct=False)

		self.assertFalse(attempt.passed)
		self.assertEqual(self._gems(GemReason.QUIZ_COMPLETE), 5)
		self.assertEqual(self._gems(GemReason.QUIZ_PASS), 0)

	def test_inactive_rules_pay_nothing(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, is_active=False)
		set_rule(GemReason.QUIZ_PASS, amount=10, is_active=False)

		self._finish(correct=True)

		self.assertEqual(self._gems(GemReason.QUIZ_COMPLETE), 0)
		self.assertEqual(self._gems(GemReason.QUIZ_PASS), 0)

	def test_the_daily_cap_stops_a_retake_loop(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=5)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=10)

		self._finish(correct=True)
		self._finish(correct=True)

		self.assertEqual(self._gems(GemReason.QUIZ_COMPLETE), 5)
		self.assertEqual(self._gems(GemReason.QUIZ_PASS), 10)

	def test_resending_a_finished_form_cannot_pay_twice(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)
		self._finish(correct=True)

		self.client.post(reverse('quiz:submit', args=[self.quiz.slug]), {})

		self.assertEqual(
			GemTransaction.objects.filter(
				user=self.user,
				reason=GemReason.QUIZ_COMPLETE,
			).count(),
			1,
		)

	def test_an_expired_attempt_pays_nothing(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)
		self.quiz.time_limit_minutes = 1
		self.quiz.save()
		self.client.post(reverse('quiz:start', args=[self.quiz.slug]))
		attempt = QuizAttempt.objects.get(user=self.user, quiz=self.quiz)
		QuizAttempt.objects.filter(pk=attempt.pk).update(
			created_at=timezone.now() - timedelta(minutes=5),
		)

		self.client.post(reverse('quiz:submit', args=[self.quiz.slug]), {})

		self.assertEqual(self._gems(GemReason.QUIZ_COMPLETE), 0)
		self.assertEqual(self._gems(GemReason.QUIZ_PASS), 0)

	def test_the_snapshot_and_result_page_show_the_gems_actually_credited(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)

		attempt = self._finish(correct=True)

		# The snapshot sums both rules as credited, so caps and inactive
		# rules are reflected in what the result page prints.
		self.assertEqual(attempt.gems_earned, 15)
		response = self.client.get(reverse('quiz:result', args=[attempt.pk]))
		self.assertContains(response, 'جم دریافتی')
		self.assertContains(response, '۱۵ جم')

	def test_a_replay_leaves_the_snapshot_untouched(self):
		set_rule(GemReason.QUIZ_COMPLETE, amount=5, daily_limit=50)
		set_rule(GemReason.QUIZ_PASS, amount=10, daily_limit=50)
		attempt = self._finish(correct=True)

		self.client.post(reverse('quiz:submit', args=[self.quiz.slug]), {})
		attempt.refresh_from_db()

		self.assertEqual(attempt.gems_earned, 15)


class AdminTests(TestCase):
	def setUp(self):
		self.quiz = make_quiz()
		self.question = add_question(self.quiz)
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000099',
		)
		self.client.force_login(self.staff)

	def test_quiz_list_is_reachable_for_the_team(self):
		response = self.client.get(reverse('admin:quiz_quiz_changelist'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.quiz.title)

	def test_quiz_add_form_offers_every_setting(self):
		response = self.client.get(reverse('admin:quiz_quiz_add'))

		self.assertEqual(response.status_code, 200)
		for field in (
			'id_title', 'id_slug', 'id_category', 'id_question_count',
			'id_time_limit_minutes', 'id_pass_score',
			'id_show_correct_answers', 'id_status',
		):
			self.assertContains(response, field)

	def test_publishing_a_quiz_makes_it_public(self):
		self.quiz.status = Quiz.Status.DRAFT
		self.quiz.save()
		self.client.get(reverse('admin:quiz_quiz_change', args=[self.quiz.pk]))

		response = self.client.post(
			reverse('admin:quiz_quiz_change', args=[self.quiz.pk]),
			{
				'title': self.quiz.title,
				'slug': self.quiz.slug,
				'description': self.quiz.description,
				'category': '',
				'question_count': '0',
				'time_limit_minutes': '',
				'pass_score': '60',
				'show_correct_answers': 'on',
				'status': 'published',
				'questions-TOTAL_FORMS': '0',
				'questions-INITIAL_FORMS': '0',
				'questions-MIN_NUM_FORMS': '0',
				'questions-MAX_NUM_FORMS': '1000',
				# QuizAttemptInline lives on the quiz too; its formset needs
				# management data or the POST re-renders as invalid.
				'attempts-TOTAL_FORMS': '0',
				'attempts-INITIAL_FORMS': '0',
				'attempts-MIN_NUM_FORMS': '0',
				'attempts-MAX_NUM_FORMS': '1000',
				'_save': 'ذخیره',
			},
		)

		self.assertEqual(response.status_code, 302)
		self.quiz.refresh_from_db()
		self.assertEqual(self.quiz.status, Quiz.Status.PUBLISHED)
		# Assert on the link, not the name: the admin's success message (still
		# in the client's cookie) quotes the quiz's title too.
		self.assertContains(
			self.client.get(reverse('quiz:list')),
			reverse('quiz:detail', args=[self.quiz.slug]),
		)

	def test_question_change_form_includes_the_choice_inline(self):
		response = self.client.get(
			reverse('admin:quiz_question_change', args=[self.question.pk]),
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'choices-0-text')
		self.assertContains(response, 'choices-0-is_correct')

	def test_attempts_cannot_be_created_by_hand(self):
		response = self.client.get(reverse('admin:quiz_quizattempt_add'))

		# `has_add_permission` is False, so the add page never opens.
		self.assertEqual(response.status_code, 403)
