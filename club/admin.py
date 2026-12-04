from django.contrib import admin
from django.db import models
from django.urls import reverse
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links
from coaches.storage import PrivateFileInput

from .models import Course, Enrollment, Episode


class EpisodeInline(admin.TabularInline):
	model = Episode
	extra = 0
	fields = ('order', 'title', 'duration', 'is_free', 'video_file')
	formfield_overrides = {models.FileField: {'widget': PrivateFileInput}}


class EnrollmentInline(admin.TabularInline):
	"""Read-only proof rows nested under the course they belong to."""

	model = Enrollment
	extra = 0
	fields = ('user', 'payment', 'last_episode', 'created_at')
	readonly_fields = ('user', 'payment', 'last_episode', 'created_at')
	can_delete = False

	def has_add_permission(self, request, obj=None):
		return False


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
	list_display = ('title', 'coach', 'level', 'price', 'status', 'created_at')
	list_filter = ('status', 'level', ('created_at', JDateFieldListFilter))
	search_fields = ('title', 'description', 'coach__display_name', 'coach__user__phone')
	list_select_related = ('coach',)
	autocomplete_fields = ('coach',)
	inlines = (EpisodeInline, EnrollmentInline)
	actions = ('publish', 'return_to_draft')

	@admin.action(description='انتشار دوره‌های انتخاب‌شده')
	def publish(self, request, queryset):
		updated = queryset.update(status=Course.Status.PUBLISHED)
		self.message_user(request, f'{updated} دوره منتشر شد.')

	@admin.action(description='بازگرداندن به پیش‌نویس')
	def return_to_draft(self, request, queryset):
		updated = queryset.update(status=Course.Status.DRAFT)
		self.message_user(request, f'{updated} دوره به پیش‌نویس بازگشت.')


@admin.register(Episode)
class EpisodeAdmin(admin.ModelAdmin):
	list_display = ('title', 'course', 'order', 'duration', 'is_free')
	list_filter = ('is_free', 'course')
	search_fields = ('title', 'course__title')
	list_select_related = ('course',)
	autocomplete_fields = ('course',)
	formfield_overrides = {models.FileField: {'widget': PrivateFileInput}}


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
	list_display = ('user', 'course', 'payment', 'created_at')
	list_filter = ('course', ('created_at', JDateFieldListFilter))
	search_fields = ('user__phone', 'course__title')
	list_select_related = ('user', 'course', 'payment')
	readonly_fields = ('user', 'course', 'payment', 'created_at')

	def get_model_perms(self, request):
		# Nested under the course as an inline; the changelist URL still
		# works (the hub links to it), it just leaves the index.
		return {}

	def has_add_permission(self, request):
		return False


@register_links
def _club_relations(user):
	"""Courses this user coaches plus every enrollment they hold."""
	q = f'?q={user.phone}'
	return [
		{
			'label': 'دوره‌های مربی‌گری',
			'count': Course.objects.filter(coach__user=user).count(),
			'url': reverse('admin:club_course_changelist') + q,
		},
		{
			'label': 'ثبت‌نام در دوره‌ها',
			'count': Enrollment.objects.filter(user=user).count(),
			'url': reverse('admin:club_enrollment_changelist') + q,
		},
	]
