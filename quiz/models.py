from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import JSONField
from django_jalali.db import models as jmodels


class QuizCategory(models.Model):
	"""One row per quiz group («تغذیه», «تمرین», «سلامت»…).

	Taxonomy is data, not code: the team adds, renames, reorders and
	deactivates categories in Django Admin and the list page renders
	whatever active rows exist. Deleting a category never breaks a quiz —
	the FK is `SET_NULL`, so the quiz simply drops out of the category
	filter and stays listed under «همه».
	"""

	objects = jmodels.jManager()

	name = models.CharField('نام دسته‌بندی', max_length=100)
	# Persian letters are allowed, so the list filters with a plain string
	# query value rather than an ASCII-only path converter.
	slug = models.SlugField('اسلاگ', max_length=100, unique=True, allow_unicode=True)
	is_active = models.BooleanField('نمایش در سایت', default=True)
	sort_order = models.PositiveSmallIntegerField('ترتیب نمایش', default=0)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)

	class Meta:
		verbose_name = 'دسته‌بندی آزمون'
		verbose_name_plural = 'دسته‌بندی‌های آزمون'
		ordering = ['sort_order', 'name']

	def clean(self):
		"""Keep the slug usable in a query string, exactly as `providers` does."""
		super().clean()
		self.slug = (self.slug or '').strip()
		if not self.slug:
			raise ValidationError({'slug': 'اسلاگ نمی‌تواند خالی باشد.'})

	def __str__(self):
		return self.name


class Quiz(models.Model):
	"""A short interactive quiz: published by the team, taken by a user.

	Visibility is a single gate — only `status='published'` reaches the
	public list and detail pages. Every scoring knob lives on the row so a
	quiz can be tuned without a deploy: how many questions are drawn, the
	time limit, the pass mark, and whether the answers are revealed.
	"""

	objects = jmodels.jManager()

	class Status(models.TextChoices):
		DRAFT = 'draft', 'پیش‌نویس'
		PUBLISHED = 'published', 'منتشرشده'

	title = models.CharField('عنوان', max_length=180)
	slug = models.SlugField('شناسهٔ نشانی', max_length=200, unique=True, allow_unicode=True)
	description = models.TextField('توضیح کوتاه', blank=True)
	category = models.ForeignKey(
		QuizCategory,
		verbose_name='دسته‌بندی',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='quizzes',
	)
	# 0 means "every servable question"; a smaller number draws that many at
	# random when the attempt starts, so a larger pool can back a short quiz.
	question_count = models.PositiveSmallIntegerField(
		'تعداد سوال',
		default=0,
		help_text='۰ یعنی همهٔ سوال‌های قابل اجرای این آزمون.',
	)
	# Optional on purpose: a blank value means the quiz has no deadline.
	time_limit_minutes = models.PositiveSmallIntegerField(
		'مدت آزمون (دقیقه)',
		null=True,
		blank=True,
		validators=[MinValueValidator(1)],
		help_text='خالی یعنی بدون محدودیت زمانی.',
	)
	pass_score = models.PositiveSmallIntegerField(
		'نمرهٔ قبولی (درصد)',
		default=60,
		validators=[MinValueValidator(1), MaxValueValidator(100)],
	)
	show_correct_answers = models.BooleanField(
		'نمایش پاسخ درست و توضیح پس از آزمون',
		default=True,
	)
	status = models.CharField('وضعیت', max_length=20, choices=Status.choices, default=Status.DRAFT)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)
	updated_at = jmodels.jDateTimeField('آخرین ویرایش', auto_now=True)

	class Meta:
		verbose_name = 'آزمون'
		verbose_name_plural = 'آزمون‌ها'
		ordering = ['-created_at']

	def __str__(self):
		return self.title


class Question(models.Model):
	"""One multiple-choice question, ordered inside its quiz.

	`explanation` is what the result page shows after a correct answer is
	revealed; it stays blank when the team has nothing to add. Whether the
	reveal happens at all is `Quiz.show_correct_answers`.
	"""

	objects = jmodels.jManager()

	quiz = models.ForeignKey(Quiz, verbose_name='آزمون', on_delete=models.CASCADE, related_name='questions')
	text = models.TextField('متن سوال')
	explanation = models.TextField('توضیح پاسخ', blank=True)
	order = models.PositiveSmallIntegerField('ترتیب نمایش', default=0)

	class Meta:
		verbose_name = 'سوال'
		verbose_name_plural = 'سوال‌ها'
		ordering = ['order', 'id']

	def __str__(self):
		return self.text[:60]


class Choice(models.Model):
	"""One answer option of a question; `is_correct` marks the right one.

	A question is only servable with at least two choices and at least one
	of them correct. Both rules are checked when choices are saved (the
	admin inline formset) and re-checked at serve time, so a half-built
	question is skipped instead of shown unanswerable.
	"""

	objects = jmodels.jManager()

	question = models.ForeignKey(Question, verbose_name='سوال', on_delete=models.CASCADE, related_name='choices')
	text = models.TextField('متن گزینه')
	is_correct = models.BooleanField('پاسخ درست', default=False)
	order = models.PositiveSmallIntegerField('ترتیب نمایش', default=0)

	class Meta:
		verbose_name = 'گزینه'
		verbose_name_plural = 'گزینه‌ها'
		ordering = ['order', 'id']

	def __str__(self):
		return self.text[:60]


class QuizAttempt(models.Model):
	"""One signed-in user's run through one quiz.

	At most one `in_progress` row per (user, quiz) — enforced by a partial
	unique constraint, so a double click on «شروع» cannot open two live
	attempts. `question_ids` freezes the drawn set at start time: grading
	and the result page always use the questions the user actually saw,
	even if the quiz is edited afterwards.

	The timestamps are plain `DateTimeField` on purpose: the deadline is
	machinery measured against `timezone.now()`, not a Jalali business
	date, which is the same rule the OTP records follow.
	"""

	objects = jmodels.jManager()

	class Status(models.TextChoices):
		IN_PROGRESS = 'in_progress', 'در حال انجام'
		COMPLETED = 'completed', 'تمام‌شده'
		EXPIRED = 'expired', 'مهلت تمام شده'

	quiz = models.ForeignKey(Quiz, verbose_name='آزمون', on_delete=models.CASCADE, related_name='attempts')
	user = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		verbose_name='کاربر',
		on_delete=models.CASCADE,
		related_name='quiz_attempts',
	)
	status = models.CharField('وضعیت', max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
	question_ids = JSONField('سوال‌های این آزمون', default=list)
	answers = JSONField('پاسخ‌های ثبت‌شده', default=dict)
	correct_count = models.PositiveSmallIntegerField('پاسخ درست', default=0)
	total = models.PositiveSmallIntegerField('تعداد سوال نمره‌گرفته‌شده', default=0)
	score = models.PositiveSmallIntegerField('نمره (درصد)', default=0)
	# Display snapshot of what `gems` actually credited for this attempt
	# (both rules, after daily caps). The ledger stays the source of truth;
	# this row just lets the result page show the real number without the
	# quiz app importing gems.
	gems_earned = models.PositiveIntegerField('جم دریافتی', default=0)
	created_at = models.DateTimeField('شروع', auto_now_add=True)
	completed_at = models.DateTimeField('پایان', null=True, blank=True)

	class Meta:
		verbose_name = 'نتیجهٔ آزمون'
		verbose_name_plural = 'نتایج آزمون'
		ordering = ['-created_at']
		constraints = [
			models.UniqueConstraint(
				fields=['user', 'quiz'],
				condition=models.Q(status='in_progress'),
				name='unique_active_quiz_attempt',
			),
		]

	@property
	def passed(self):
		"""A pass needs a finished (not abandoned, not expired) attempt."""
		return self.status == self.Status.COMPLETED and self.score >= self.quiz.pass_score

	def __str__(self):
		return f'{self.user} — {self.quiz} — {self.score}%'
