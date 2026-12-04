from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
from django.urls import reverse
from django.utils.text import slugify

from accounts.admin_links import register as register_links

from .models import Choice, Question, Quiz, QuizAttempt, QuizCategory


@admin.register(QuizCategory)
class QuizCategoryAdmin(admin.ModelAdmin):
	"""The extensible taxonomy: add a row here and the list page shows it."""

	list_display = ('name', 'slug', 'is_active', 'sort_order')
	list_editable = ('is_active', 'sort_order')
	search_fields = ('name', 'slug')


class QuestionInline(admin.TabularInline):
	"""Question text lives on the quiz; choices are edited on the question."""

	model = Question
	extra = 1
	fields = ('order', 'text', 'explanation')


class ChoiceInlineFormSet(BaseInlineFormSet):
	"""Enforce the two rules that make a question answerable.

	`min_num` already demands two rows, but a row count cannot see whether
	any of them is marked correct — that is what this adds. Both checks
	repeat here so a formset that bypassed `validate_min` still cannot
	save a question nobody could answer.
	"""

	def clean(self):
		super().clean()
		if any(form.errors for form in self.forms):
			# The per-field errors already block the save; don't bury them.
			return
		live = [
			form.cleaned_data
			for form in self.forms
			if getattr(form, 'cleaned_data', None)
			and form.cleaned_data.get('text')
			and not form.cleaned_data.get('DELETE')
		]
		if len(live) < 2:
			raise ValidationError('هر سوال باید دست‌کم دو گزینه داشته باشد.')
		if not any(data.get('is_correct') for data in live):
			raise ValidationError('دست‌کم یک گزینه باید به‌عنوان پاسخ درست علامت بخورد.')


class ChoiceInline(admin.TabularInline):
	model = Choice
	extra = 2
	min_num = 2
	validate_min = True
	fields = ('order', 'text', 'is_correct')
	formset = ChoiceInlineFormSet


class QuizAttemptInline(admin.TabularInline):
	"""Read-only results nested under the quiz they belong to."""

	model = QuizAttempt
	extra = 0
	fields = ('user', 'status', 'correct_count', 'total', 'score', 'completed_at')
	readonly_fields = fields
	can_delete = False

	def has_add_permission(self, request, obj=None):
		return False


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
	"""Where choices are actually edited, next to the question they belong to."""

	list_display = ('text', 'quiz', 'order')
	list_filter = ('quiz',)
	search_fields = ('text', 'quiz__title')
	list_select_related = ('quiz',)
	autocomplete_fields = ('quiz',)
	fields = ('quiz', 'order', 'text', 'explanation')
	inlines = (ChoiceInline,)


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
	"""«مدیریت آزمون‌ها»: build a quiz, add its questions, publish it.

	`status` is list-editable, so taking a quiz live is one click and needs
	no form save — the same shape as flipping a provider off the site.
	"""

	list_display = (
		'title', 'category', 'status', 'pass_score', 'time_limit_minutes',
		'show_correct_answers', 'created_at',
	)
	list_filter = ('status', 'category', 'show_correct_answers')
	search_fields = ('title', 'slug', 'description')
	list_editable = ('status',)
	list_select_related = ('category',)
	autocomplete_fields = ('category',)
	fields = (
		'title',
		'slug',
		'description',
		'category',
		'question_count',
		'time_limit_minutes',
		'pass_score',
		'show_correct_answers',
		'status',
		'created_at',
		'updated_at',
	)
	readonly_fields = ('created_at', 'updated_at')
	inlines = (QuestionInline, QuizAttemptInline)

	def save_model(self, request, obj, form, change):
		# An empty slug is derived from the title, Persian letters included,
		# exactly as the weblog does it.
		if not obj.slug:
			obj.slug = self._unique_slug(obj)
		super().save_model(request, obj, form, change)

	@staticmethod
	def _unique_slug(quiz):
		base = slugify(quiz.title, allow_unicode=True) or 'quiz'
		slug = base
		suffix = 2
		while Quiz.objects.filter(slug=slug).exclude(pk=quiz.pk).exists():
			slug = f'{base}-{suffix}'
			suffix += 1
		return slug


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
	"""The results inbox: rows arrive only from taking a quiz.

	Everything is read-only — the operator's job is reading the outcome,
	not inventing one, because a hand-typed row would claim gems the user
	never earned.
	"""

	list_display = (
		'user', 'quiz', 'status', 'correct_count', 'total', 'score',
		'created_at', 'completed_at',
	)
	list_filter = ('status', 'quiz')
	search_fields = ('user__phone', 'quiz__title')
	list_select_related = ('user', 'quiz')
	readonly_fields = (
		'quiz', 'user', 'status', 'question_ids', 'answers',
		'correct_count', 'total', 'score', 'gems_earned',
		'created_at', 'completed_at',
	)

	def get_model_perms(self, request):
		# Nested under the quiz as an inline; the changelist URL still works
		# (the user hub links to it), it just leaves the index.
		return {}

	def has_add_permission(self, request):
		# Attempts are written by the taking flow, never by a blank form.
		return False


@register_links
def _quiz_relations(user):
	return [{
		'label': 'نتایج آزمون‌ها',
		'count': QuizAttempt.objects.filter(user=user).count(),
		'url': reverse('admin:quiz_quizattempt_changelist') + f'?q={user.phone}',
	}]
