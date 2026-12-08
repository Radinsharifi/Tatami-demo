from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

PROJECT_APPS_IN_ORDER = [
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

PERSIAN_NAMES_IN_ORDER = [
	'حساب‌ها',
	'مربیان',
	'مدیریت باشگاه‌ها',
	'فروشگاه',
	'سفارش‌ها',
	'جم‌ها',
	'مسترکلاس',
	'آزمون‌ها',
	'خدمات تخصصی',
	'وبلاگ',
]


class AdminIndexTests(TestCase):
	"""The panel opens in the team's order, with Persian labels throughout."""

	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000090',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(self.staff)

	def test_apps_are_ordered_by_importance_and_named_in_persian(self):
		response = self.client.get(reverse('admin:index'))

		app_list = response.context['app_list']
		self.assertEqual([app['app_label'] for app in app_list][:10], PROJECT_APPS_IN_ORDER)
		self.assertEqual([app['name'] for app in app_list][:10], PERSIAN_NAMES_IN_ORDER)

	def test_the_django_built_ins_come_after_every_project_app(self):
		response = self.client.get(reverse('admin:index'))

		labels = [app['app_label'] for app in response.context['app_list']]
		self.assertIn('auth', labels)
		self.assertGreater(labels.index('auth'), len(PROJECT_APPS_IN_ORDER) - 1)

	def test_the_panel_chrome_is_persian(self):
		response = self.client.get(reverse('admin:index'))

		self.assertContains(response, 'پنل مدیریت تاتامی پلاس')
		self.assertContains(response, 'مدیریت محتوا')


class AdminWorkbenchTests(TestCase):
	"""The index doubles as a pending-work dashboard."""

	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000091',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(self.staff)

	def test_the_index_lists_the_pending_work_cards(self):
		response = self.client.get(reverse('admin:index'))

		workbench = response.context['workbench']
		self.assertEqual(len(workbench), 6)
		self.assertEqual(
			[card['label'] for card in workbench],
			[
				'سفارش‌های در انتظار پرداخت',
				'پرداخت‌های در انتظار',
				'سرنخ‌های جدید مربی',
				'پروفایل‌های مربی در انتظار بررسی',
				'دوره‌های در انتظار بررسی',
				'درخواست‌های جدید خدمات',
			],
		)
		for card in workbench:
			self.assertEqual(card['count'], 0)
			self.assertIn('?status=', card['url'])
		self.assertContains(response, 'کارهای در انتظار')

	def test_a_card_links_to_its_filtered_changelist(self):
		from orders.models import Order

		user = get_user_model().objects.create_user(phone='09120000092', password='x')
		Order.objects.create(
			user=user,
			status='pending_payment',
			subtotal=100000,
			shipping_cost=50000,
			total=150000,
			province='تهران',
			city='تهران',
			full_address='خیابان آزادی',
			postal_code='1234567890',
		)

		response = self.client.get(reverse('admin:index'))

		card = next(c for c in response.context['workbench'] if c['label'] == 'سفارش‌های در انتظار پرداخت')
		self.assertEqual(card['count'], 1)
		self.assertIn('?status=pending_payment', card['url'])


class AdminRelatedRecordsTests(TestCase):
	"""A user's change page hubs out to every record that belongs to them."""

	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000093',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(self.staff)
		self.user = get_user_model().objects.create_user(phone='09120000094', password='x')

	def test_the_change_form_renders_the_related_records_table(self):
		response = self.client.get(reverse('admin:accounts_user_change', args=[self.user.pk]))

		self.assertContains(response, 'رکوردهای وابسته')
		links = response.context['related_links']
		self.assertTrue(links)
		for row in links:
			self.assertIn('label', row)
			self.assertIn('count', row)
			self.assertIn('url', row)

	def test_the_related_rows_point_at_phone_searchable_changelists(self):
		response = self.client.get(reverse('admin:accounts_user_change', args=[self.user.pk]))

		urls = [row['url'] for row in response.context['related_links']]
		self.assertTrue(any(reverse('admin:orders_order_changelist') in u for u in urls))
		self.assertTrue(any(reverse('admin:gems_gemtransaction_changelist') in u for u in urls))
		self.assertTrue(all(f'?q={self.user.phone}' in u for u in urls))


class AdminConsolidationTests(TestCase):
	"""Child models live under their parents, not as index entries."""

	HIDDEN_MODELS = {'coachinvite', 'coachstudent', 'enrollment', 'quizattempt'}

	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000095',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(self.staff)

	def test_child_models_are_absent_from_the_index(self):
		response = self.client.get(reverse('admin:index'))

		shown = {
			model['object_name'].lower()
			for app in response.context['app_list']
			for model in app['models']
		}
		self.assertFalse(self.HIDDEN_MODELS & shown)

	def test_hidden_child_changelists_still_resolve(self):
		for app_label, model in (
			('coaches', 'coachinvite'),
			('coaches', 'coachstudent'),
			('club', 'enrollment'),
			('quiz', 'quizattempt'),
		):
			with self.subTest(model=model):
				response = self.client.get(reverse(f'admin:{app_label}_{model}_changelist'))
				self.assertEqual(response.status_code, 200)
