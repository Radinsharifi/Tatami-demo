from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import services
from .models import Quiz, QuizAttempt, QuizCategory
from .signals import attempt_completed

FINISHED = [QuizAttempt.Status.COMPLETED, QuizAttempt.Status.EXPIRED]


def quiz_list(request):
	"""Published quizzes only, optionally narrowed to one active category."""
	quizzes = Quiz.objects.filter(status=Quiz.Status.PUBLISHED).select_related('category')
	# A chip only appears when it would lead somewhere: active category,
	# and at least one published quiz behind it.
	categories = (
		QuizCategory.objects
		.filter(is_active=True, quizzes__status=Quiz.Status.PUBLISHED)
		.distinct()
	)
	active_category = request.GET.get('category', '')
	if active_category:
		# An unknown or deactivated slug narrows to nothing and the page
		# renders its empty state — it is a filter, not a resource.
		quizzes = quizzes.filter(category__slug=active_category, category__is_active=True)

	# Plain `?q=` over the title and description; whitespace is no search.
	query = request.GET.get('q', '').strip()
	if query:
		quizzes = quizzes.filter(Q(title__icontains=query) | Q(description__icontains=query))

	page = Paginator(quizzes, 12).get_page(request.GET.get('page'))
	return render(request, 'quiz/list.html', {
		'page': page,
		'categories': categories,
		'active_category': active_category,
		'query': query,
	})


def quiz_detail(request, slug):
	"""One published quiz: what it is, and how to begin it."""
	quiz = get_object_or_404(Quiz, slug=slug, status=Quiz.Status.PUBLISHED)
	context = {
		'quiz': quiz,
		'presented_count': services.presented_count(quiz),
	}
	if request.user.is_authenticated:
		context['attempt'] = _active_attempt(request.user, quiz)
	return render(request, 'quiz/detail.html', context)


@login_required
@require_POST
def quiz_start(request, slug):
	"""Open an attempt, or hand back the one already open.

	Starting is idempotent: a second click resumes the live attempt instead
	of drawing a second one, and the partial unique constraint on
	(user, quiz, in_progress) is the backstop if two requests race.
	"""
	quiz = get_object_or_404(Quiz, slug=slug, status=Quiz.Status.PUBLISHED)
	attempt = _active_attempt(request.user, quiz)
	if attempt is not None:
		return _resume_or_void(request, quiz, attempt)

	question_ids = services.sample_question_ids(quiz)
	if not question_ids:
		messages.error(request, 'این آزمون فعلاً سوال قابل اجرایی ندارد.')
		return redirect('quiz:detail', slug=quiz.slug)

	try:
		with transaction.atomic():
			attempt = QuizAttempt.objects.create(
				user=request.user,
				quiz=quiz,
				question_ids=question_ids,
			)
	except IntegrityError:
		# A double click lost the race: keep the row that won and carry on
		# with it rather than failing the request.
		attempt = _active_attempt(request.user, quiz)
		if attempt is None:
			raise
	return redirect('quiz:take', slug=quiz.slug)


@login_required
def quiz_take(request, slug):
	"""Render the drawn questions of the live attempt."""
	quiz = get_object_or_404(Quiz, slug=slug, status=Quiz.Status.PUBLISHED)
	attempt = _active_attempt(request.user, quiz)
	if attempt is None:
		return _nudge(request, quiz)

	if services.is_overdue(attempt, quiz):
		services.void(attempt)
		messages.warning(request, 'مهلت این آزمون تمام شد و پاسخ‌ها ثبت نشدند.')
		return redirect('quiz:result', pk=attempt.pk)

	questions = services.presented(attempt)
	if not questions:
		# Every drawn question was deleted or broken after the start.
		services.void(attempt)
		messages.error(request, 'سوال‌های این آزمون در دسترس نیستند؛ نتیجه با نمرهٔ صفر ثبت شد.')
		return redirect('quiz:result', pk=attempt.pk)

	return render(request, 'quiz/take.html', {
		'quiz': quiz,
		'attempt': attempt,
		'questions': questions,
		'deadline': services.deadline_of(attempt, quiz),
	})


@login_required
@require_POST
def quiz_submit(request, slug):
	"""Grade the live attempt and publish its result.

	A repeat POST finds no live attempt and lands on the existing result,
	so a double click, a re-sent form after a network error, or a browser
	retry can neither grade twice nor pay twice.
	"""
	quiz = get_object_or_404(Quiz, slug=slug, status=Quiz.Status.PUBLISHED)
	attempt = _active_attempt(request.user, quiz)
	if attempt is None:
		return _nudge(request, quiz)

	if services.is_overdue(attempt, quiz):
		services.void(attempt)
		messages.warning(request, 'مهلت این آزمون تمام شد و پاسخ‌ها ثبت نشدند.')
		return redirect('quiz:result', pk=attempt.pk)

	services.grade(attempt, services.collect_answers(request.POST))
	attempt.status = QuizAttempt.Status.COMPLETED
	attempt.completed_at = timezone.now()
	attempt.save(update_fields=[
		'status', 'completed_at', 'answers', 'correct_count', 'total', 'score',
	])
	attempt_completed.send(
		sender=QuizAttempt,
		user=request.user,
		quiz=quiz,
		attempt=attempt,
	)
	messages.success(request, 'نتیجهٔ آزمون شما ثبت شد.')
	return redirect('quiz:result', pk=attempt.pk)


@login_required
def attempt_result(request, pk):
	"""The score, plus the per-question review when the quiz allows it."""
	attempt = get_object_or_404(
		QuizAttempt,
		pk=pk,
		user=request.user,
		status__in=FINISHED,
	)
	quiz = attempt.quiz
	review = []
	if quiz.show_correct_answers and attempt.status == QuizAttempt.Status.COMPLETED:
		chosen = {int(key): value for key, value in attempt.answers.items()}
		for question in services.presented(attempt):
			review.append({
				'question': question,
				'choices': list(question.choices.all()),
				'picked': chosen.get(question.pk),
			})

	return render(request, 'quiz/result.html', {
		'attempt': attempt,
		'quiz': quiz,
		'review': review,
	})


@login_required
def attempt_history(request):
	"""Every attempt this account has finished, newest first."""
	attempts = request.user.quiz_attempts.select_related('quiz')
	page = Paginator(attempts, 20).get_page(request.GET.get('page'))
	return render(request, 'quiz/history.html', {'page': page})


def _active_attempt(user, quiz):
	return QuizAttempt.objects.filter(
		user=user,
		quiz=quiz,
		status=QuizAttempt.Status.IN_PROGRESS,
	).first()


def _resume_or_void(request, quiz, attempt):
	"""An open attempt continues — unless its deadline already passed."""
	if services.is_overdue(attempt, quiz):
		services.void(attempt)
		messages.warning(request, 'مهلت این آزمون تمام شده بود؛ نتیجه با نمرهٔ صفر ثبت شد.')
		return redirect('quiz:result', pk=attempt.pk)
	messages.info(request, 'آزمون نیمه‌کارهٔ شما ادامه دارد.')
	return redirect('quiz:take', slug=quiz.slug)


def _nudge(request, quiz):
	"""There is no live attempt: show the last result, or send them back."""
	finished = (
		QuizAttempt.objects
		.filter(user=request.user, quiz=quiz, status__in=FINISHED)
		.order_by('-created_at')
		.first()
	)
	if finished is not None:
		messages.info(request, 'این آزمون را قبلاً تمام کرده‌اید؛ نتیجهٔ آخرین تلاش را می‌بینید.')
		return redirect('quiz:result', pk=finished.pk)
	messages.info(request, 'برای شروع، ابتدا دکمهٔ شروع آزمون را بزنید.')
	return redirect('quiz:detail', slug=quiz.slug)
