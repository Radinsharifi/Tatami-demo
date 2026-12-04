from django.contrib import admin
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links

from .models import CoachInvite, CoachPortfolio, CoachStudent
from .storage import PrivateFileInput


class CoachInviteInline(admin.TabularInline):
	"""Invite codes live on the coach, not as their own index entry."""

	model = CoachInvite
	extra = 0
	fields = ('code', 'label', 'max_uses', 'uses', 'is_active', 'expires_at')
	readonly_fields = ('uses',)


class CoachStudentInline(admin.TabularInline):
	"""Rows arrive only from redeeming a code, so never add or delete here."""

	model = CoachStudent
	extra = 0
	fields = ('student', 'invite', 'created_at')
	readonly_fields = ('student', 'invite', 'created_at')
	can_delete = False

	def has_add_permission(self, request, obj=None):
		return False


@admin.register(CoachPortfolio)
class CoachPortfolioAdmin(admin.ModelAdmin):
	list_display = ('display_name', 'user', 'belt', 'gym', 'status', 'is_published', 'updated_at')
	list_filter = ('status', 'is_published', ('submitted_at', JDateFieldListFilter))
	search_fields = ('display_name', 'user__phone', 'gym__name', 'coaching_level')
	list_select_related = ('user', 'gym')
	autocomplete_fields = ('user', 'gym')
	inlines = (CoachInviteInline, CoachStudentInline)
	readonly_fields = (
		'certificate_download',
		'created_at',
		'updated_at',
		'submitted_at',
		'reviewed_at',
	)
	fields = (
		'user',
		'display_name',
		'headline',
		'biography',
		'avatar',
		'coaching_level',
		'specializations',
		'years_experience',
		'belt',
		'gym',
		'certificate_details',
		'certificate_document',
		'certificate_download',
		'status',
		'rejection_reason',
		'is_published',
		'submitted_at',
		'reviewed_at',
		'created_at',
		'updated_at',
	)

	@admin.display(description='فایل مدرک')
	def certificate_download(self, portfolio):
		if not portfolio.certificate_document:
			return 'فایلی بارگذاری نشده است'
		url = reverse('coaches:certificate_download', args=[portfolio.pk])
		return format_html('<a href="{}">دریافت فایل مدرک</a>', url)

	def formfield_for_dbfield(self, db_field, request, **kwargs):
		if db_field.name == 'certificate_document':
			# Private storage refuses `.url()`, which the default widget calls
			# while rendering the current file.
			kwargs['widget'] = PrivateFileInput
		return super().formfield_for_dbfield(db_field, request, **kwargs)

	def save_model(self, request, obj, form, change):
		# Review timestamps follow the lifecycle, like the old application admin.
		if not obj.submitted_at and obj.status in (
			CoachPortfolio.Status.PENDING_REVIEW,
			CoachPortfolio.Status.APPROVED,
			CoachPortfolio.Status.PUBLISHED,
			CoachPortfolio.Status.REJECTED,
		):
			obj.submitted_at = timezone.now()
		if obj.status in (CoachPortfolio.Status.APPROVED, CoachPortfolio.Status.REJECTED) and not obj.reviewed_at:
			obj.reviewed_at = timezone.now()
		super().save_model(request, obj, form, change)


@admin.register(CoachInvite)
class CoachInviteAdmin(admin.ModelAdmin):
	list_display = ('code', 'coach', 'label', 'uses', 'max_uses', 'is_active', 'expires_at', 'created_at')
	list_filter = ('is_active', ('created_at', JDateFieldListFilter))
	search_fields = ('code', 'label', 'coach__display_name', 'coach__user__phone')
	list_select_related = ('coach',)
	autocomplete_fields = ('coach',)
	readonly_fields = ('code', 'uses', 'created_at')
	fields = ('coach', 'code', 'label', 'max_uses', 'uses', 'is_active', 'expires_at', 'created_at')

	def get_model_perms(self, request):
		# Nested under the coach's page as an inline; the changelist URL
		# still works, it just isn't a separate index entry.
		return {}


@admin.register(CoachStudent)
class CoachStudentAdmin(admin.ModelAdmin):
	list_display = ('coach', 'student', 'invite', 'created_at')
	list_filter = (('created_at', JDateFieldListFilter),)
	search_fields = ('coach__display_name', 'coach__user__phone', 'student__phone', 'student__first_name')
	list_select_related = ('coach', 'student', 'invite')
	readonly_fields = ('coach', 'student', 'invite', 'created_at')

	def get_model_perms(self, request):
		# Same as the invite codes: reachable from the coach's page, not
		# listed on the index.
		return {}

	def has_add_permission(self, request):
		# Rows are created only by redeeming a code, which also bumps `uses`.
		return False


@register_links
def _coach_relations(user):
	"""Portfolio (direct link when it exists) plus counts for codes/students."""
	portfolio = CoachPortfolio.objects.filter(user=user).first()
	q = f'?q={user.phone}'
	return [
		{
			'label': 'پورتفولیوی مربی',
			'count': 1 if portfolio else 0,
			'url': (
				reverse('admin:coaches_coachportfolio_change', args=[portfolio.pk])
				if portfolio
				else reverse('admin:coaches_coachportfolio_changelist') + q
			),
		},
		{
			'label': 'کدهای دعوت مربی',
			'count': CoachInvite.objects.filter(coach__user=user).count(),
			'url': reverse('admin:coaches_coachinvite_changelist') + q,
		},
		{
			'label': 'ارتباط با هنرجوها',
			'count': CoachStudent.objects.filter(Q(coach__user=user) | Q(student=user)).count(),
			'url': reverse('admin:coaches_coachstudent_changelist') + q,
		},
	]
