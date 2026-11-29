from django.contrib import admin
from django_jalali.admin.filters import JDateFieldListFilter

from .models import Provider, ServiceCategory, ServiceRequest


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
	search_fields = ('phone', 'message', 'provider__name')
	list_editable = ('status',)
	readonly_fields = ('provider', 'requester', 'phone', 'message', 'notified', 'created_at')

	def has_add_permission(self, request):
		# Requests come from the site, never from a blank admin form.
		return False
