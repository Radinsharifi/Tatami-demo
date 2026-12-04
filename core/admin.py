"""Admin-wide presentation: Persian chrome and an importance-based order.

Django sorts the index apps alphabetically by `verbose_name`, which scrambles
the order the flows are actually visited in, and its built-in labels are
English. The class swap below keeps every model registration on the default
`admin.site` singleton intact — only the class behind it changes — and this
module is imported automatically by the admin autodiscovery, so no settings
wiring is needed. Model labels themselves are already Persian, on the models.
"""

from django.apps import apps
from django.contrib import admin

# Who the user is first, then the people and places behind the content, then
# money, then what gets published. Anything not listed here (the Django
# built-ins) keeps its place at the end.
APP_ORDER = [
	'accounts',
	'coaches',
	'gyms',
	'store',
	'orders',
	'gems',
	'club',
	'quiz',
	'providers',
	'blog',
]
RANK = {app_label: index for index, app_label in enumerate(APP_ORDER)}


class OrderedAdminSite(admin.AdminSite):
	"""The default site: importance order plus the pending-work dashboard."""

	index_template = 'admin/tatami_index.html'

	def get_app_list(self, request, app_label=None):
		app_list = super().get_app_list(request, app_label)
		return sorted(
			app_list,
			key=lambda app: (RANK.get(app['app_label'], len(APP_ORDER)), app['name'].lower()),
		)

	def index(self, request, extra_context=None):
		from django.apps import apps as django_apps
		from django.urls import reverse

		cards = (
			('سفارش‌های در انتظار پرداخت', 'orders', 'Order', 'pending_payment'),
			('پرداخت‌های در انتظار', 'orders', 'Payment', 'pending'),
			('سرنخ‌های جدید مربی', 'accounts', 'SignupLead', 'new'),
			('پروفایل‌های مربی در انتظار بررسی', 'coaches', 'CoachPortfolio', 'pending_review'),
			('دوره‌های در انتظار بررسی', 'club', 'Course', 'pending_review'),
			('درخواست‌های جدید خدمات', 'providers', 'ServiceRequest', 'new'),
		)
		workbench = []
		for label, app_label, model_name, status in cards:
			model = django_apps.get_model(app_label, model_name)
			workbench.append({
				'label': label,
				'count': model.objects.filter(status=status).count(),
				'url': reverse(f'admin:{app_label}_{model_name.lower()}_changelist') + f'?status={status}',
			})
		extra_context = extra_context or {}
		extra_context['workbench'] = workbench
		return super().index(request, extra_context=extra_context)


admin.site.__class__ = OrderedAdminSite

admin.site.site_header = 'پنل مدیریت تاتامی پلاس'
admin.site.site_title = 'مدیریت تاتامی پلاس'
admin.site.index_title = 'مدیریت محتوا'

# The auth app ships an English label ("Authentication and Authorization").
# It is display-only, so relabel it here rather than subclassing its
# AppConfig in settings.
apps.get_app_config('auth').verbose_name = 'کاربران و گروه‌ها'
