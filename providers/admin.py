from django.contrib import admin
from django.urls import reverse
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links

from .models import Provider, ServiceCategory, ServiceRequest
from .services import send_request_notification


@admin.register(ServiceCategory)
class ServiceCategoryAdmin(admin.ModelAdmin):
	"""The extensible taxonomy: add a row here and the directory shows it."""

	list_display = ('name', 'slug', 'is_active', 'sort_order')
	list_editable = ('is_active', 'sort_order')
	search_fields = ('name', 'slug')


@admin.register(Provider)
class ProviderAdmin(admin.ModelAdmin):
	"""«مدیریت خدمات تخصصی»: the only place provider data is written.

	`is_active` is list-editable, so switching a card off the site is one
	click and needs no form save — the acceptance check for "ویرایش و
	غیرفعال‌سازی بدون خطا".
	"""

	list_display = ('name', 'specialty', 'category', 'phone', 'is_active', 'created_at')
	list_filter = ('is_active', 'category', ('created_at', JDateFieldListFilter))
	search_fields = ('name', 'specialty', 'phone', 'address')
	list_editable = ('is_active',)
	fields = (
		'name',
		'category',
		'specialty',
		'short_description',
		'description',
		'phone',
		'address',
		'website',
		'logo',
		'is_active',
	)
	readonly_fields = ('created_at', 'updated_at')


@admin.register(ServiceRequest)
class ServiceRequestAdmin(admin.ModelAdmin):
	"""The team's inbox: rows arrive only from the public request flow.

	Everything the visitor wrote is read-only — the operator's job is the
	status workflow (`new` → `contacted` → `closed`) plus watching the
	`notified` flag until a real SMS gateway is configured.
	"""

	list_display = ('provider', 'phone', 'status', 'notified', 'created_at')
	list_filter = ('status', 'notified', ('created_at', JDateFieldListFilter))
	search_fields = ('phone', 'message', 'provider__name', 'requester__phone')
	list_select_related = ('provider', 'requester')
	list_editable = ('status',)
	autocomplete_fields = ('provider',)
	readonly_fields = ('provider', 'requester', 'phone', 'message', 'idempotency_key', 'notified', 'created_at')
	actions = ('resend_notification',)

	@admin.action(description='ارسال دوبارهٔ پیامک')
	def resend_notification(self, request, queryset):
		"""Retry the provider text for rows whose SMS never left.

		`services.send_request_notification` never raises — a broken or
		unconfigured backend just reports `False` — so this action only
		counts and reports: rows already sent are skipped, failures stay
		`notified=False` for the next try, and the operator sees Persian
		counts instead of a 500."""
		sent = already_sent = failed = 0
		for service_request in queryset:
			if service_request.notified:
				already_sent += 1
				continue
			if send_request_notification(service_request):
				service_request.notified = True
				service_request.save(update_fields=['notified'])
				sent += 1
			else:
				failed += 1
		self.message_user(
			request,
			f'{sent} پیامک ارسال شد؛ {already_sent} قبلاً ارسال شده بود؛ {failed} ناموفق بود.',
		)

	def has_add_permission(self, request):
		# Requests come from the site, never from a blank admin form.
		return False


@register_links
def _service_request_relations(user):
	return [{
		'label': 'درخواست‌های خدمات',
		'count': ServiceRequest.objects.filter(requester=user).count(),
		'url': reverse('admin:providers_servicerequest_changelist') + f'?q={user.phone}',
	}]
