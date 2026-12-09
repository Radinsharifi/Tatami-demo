import tempfile
from io import StringIO

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.sms import MeliPayamakError
from coaches.models import private_storage as coach_private_storage
from club.models import private_storage as club_private_storage
from core.management.commands.sms_send import DEFAULT_TEXT
from orders.models import Order
from providers.models import Provider, ServiceCategory, ServiceRequest
from store.models import ProductVariant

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


# One row per app the seeder is expected to touch: the models a tester
# actually opens, not every table (OTP codes, for instance, are machinery
# that only the login flow may write).
SEEDED_MODELS = [
	'accounts.User',
	'accounts.SignupLead',
	'accounts.StudentProfile',
	'store.ProductVariant',
	'store.Cart',
	'store.CartItem',
	'orders.Address',
	'orders.Order',
	'orders.OrderItem',
	'orders.Payment',
	'club.Course',
	'club.Episode',
	'club.Enrollment',
	'club.EpisodeCompletion',
	'coaches.CoachPortfolio',
	'coaches.CoachInvite',
	'coaches.CoachStudent',
	'gyms.Gym',
	'gyms.GymWorkingHour',
	'gyms.GymStudent',
	'quiz.Quiz',
	'quiz.QuizAttempt',
	'providers.Provider',
	'providers.ServiceRequest',
	'blog.Post',
	'blog.PostReference',
	'gems.GemTransaction',
]


class SeedDemoCommandTests(TestCase):
	"""`seed_demo` fills every app and never grows on a second run."""

	def setUp(self):
		self.out = StringIO()
		# The seeder writes a private certificate and a private lesson video.
		# Both storages read their root at import time, so they are pointed at
		# a temp directory by hand and restored afterwards — otherwise every
		# test run would drop files into `private_uploads/`.
		self.tmp = tempfile.TemporaryDirectory()
		self.addCleanup(self.tmp.cleanup)
		for storage in (coach_private_storage, club_private_storage):
			self.addCleanup(setattr, storage, 'location', storage.location)
			storage.location = self.tmp.name

	@staticmethod
	def row_counts():
		"""Every project app's row counts, in a stable order."""
		return {
			model._meta.label: model.objects.count()
			for app_label in PROJECT_APPS_IN_ORDER
			for model in apps.get_app_config(app_label).get_models()
		}

	def run_seed(self):
		call_command('seed_demo', stdout=self.out)

	def test_every_project_app_ends_up_with_data(self):
		self.run_seed()

		counts = self.row_counts()
		empty = [label for label in SEEDED_MODELS if not counts[label]]
		self.assertEqual(empty, [], f'apps the seeder leaves empty: {empty}')

	def test_running_it_again_changes_nothing(self):
		# Counts alone would miss the state that is *not* a row: the stock a
		# settled order took, and the balance the ledger caches.
		def snapshot():
			return (
				self.row_counts(),
				ProductVariant.objects.get(sku='SEED-gi-top').stock_quantity,
				get_user_model().objects.get(phone='09120000099').gem_balance,
			)

		self.run_seed()
		after_first = snapshot()

		self.run_seed()

		self.assertEqual(snapshot(), after_first)

	def test_the_admin_workbench_cards_are_all_populated(self):
		self.run_seed()
		staff = get_user_model().objects.create_superuser(
			phone='09120000089',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(staff)

		response = self.client.get(reverse('admin:index'))

		empty_cards = [
			card['label']
			for card in response.context['workbench']
			if not card['count']
		]
		self.assertEqual(empty_cards, [], f'empty dashboard cards: {empty_cards}')

	def test_a_settled_order_priced_itself_from_the_variant_rows(self):
		self.run_seed()

		order = Order.objects.get(number='TP-SEEDPAID0001')
		variant = ProductVariant.objects.get(sku='SEED-gi-top')
		line = order.items.get()
		self.assertEqual(order.subtotal, line.unit_price * line.quantity)
		self.assertEqual(order.total, order.subtotal + order.shipping_cost)
		# The seeded stock is 8 and one unit went to this order, so the
		# seeder performed the same conditional decrement the callback does.
		self.assertEqual(variant.stock_quantity, 7)


# Stand-ins for the gateway. `import_string` builds a fresh one on every
# run, so what a fake saw has to live at module level for the test to read
# it back afterwards.
SENT = []
OTP = []
SHARED = []
DELIVERIES = []


class RecordingSMSBackend:
	def send_text(self, phone, message):
		SENT.append((phone, message))
		return [42]

	def send_shared(self, phone, body_id, arg=''):
		SHARED.append((phone, body_id, arg))
		return [43]

	def send_otp(self, phone, code):
		OTP.append((phone, code))
		return '711270'

	def delivery_status(self, rec_ids):
		DELIVERIES.append(list(rec_ids))
		return [
			{'rec_id': rec_id, 'code': 0, 'status': 'ارسال شده'}
			for rec_id in rec_ids
		]


class TextOnlySMSBackend:
	"""A backend from before delivery reports existed — no `delivery_status`."""

	def send_text(self, phone, message):
		SENT.append((phone, message))
		return [42]


class FailingSMSBackend:
	def send_text(self, phone, message):
		raise MeliPayamakError('ارسال نشده')


@override_settings(
	SMS_BACKEND='core.tests.RecordingSMSBackend',
	MELIPAYAMAK_BODY_ID=613279,
)
class SmsSendCommandTests(TestCase):
	"""The manual probe drives the same backend the views use.

	Every assertion is about the command's contract — who it texts, with
	what, and whether it can be talked out of sending — because the
	gateway's own answers are pinned in `accounts.tests`.
	"""

	def setUp(self):
		SENT.clear()
		OTP.clear()
		SHARED.clear()
		DELIVERIES.clear()
		self.out = StringIO()

	def run_command(self, *args):
		call_command('sms_send', *args, stdout=self.out)
		return self.out.getvalue()

	def make_request(self):
		category = ServiceCategory.objects.create(name='فیزیوتراپی', slug='physio')
		provider = Provider.objects.create(
			name='دکتر نمونه',
			category=category,
			specialty='فیزیوتراپی',
			phone='09120000097',
		)
		return ServiceRequest.objects.create(
			provider=provider,
			phone='09120000096',
			message='لطفاً تماس بگیرید',
		)

	def test_a_text_goes_out_through_the_configured_backend(self):
		output = self.run_command('--to', '09123456789', '--text', 'سلام')

		self.assertEqual(SENT, [('09123456789', 'سلام')])
		self.assertIn('42', output)

	def test_the_recipient_is_normalized_before_it_is_sent(self):
		# The command is typed by hand, so it accepts the same spellings the
		# login form does rather than demanding a perfect 09… string.
		self.run_command('--to', '+98 912 345 6789', '--text', 'سلام')

		self.assertEqual(SENT[0][0], '09123456789')

	def test_a_bare_text_flag_sends_the_default_probe(self):
		self.run_command('--to', '09123456789', '--text')

		self.assertEqual(SENT[0][1], DEFAULT_TEXT)

	def test_an_otp_uses_the_otp_route_not_the_text_one(self):
		output = self.run_command('--to', '09123456789', '--otp')

		self.assertEqual(OTP, [('09123456789', '00000')])
		self.assertEqual(SENT, [])
		self.assertIn('711270', output)

	def test_shared_sends_the_preapproved_body_with_its_single_argument(self):
		output = self.run_command('--to', '09123456789', '--shared', '--arg', 'سلام')

		self.assertEqual(SHARED, [('09123456789', 613279, 'سلام')])
		self.assertEqual(SENT, [])
		self.assertIn('43', output)

	def test_shared_sends_without_an_argument_when_the_body_has_no_placeholder(self):
		self.run_command('--to', '09123456789', '--shared')

		self.assertEqual(SHARED, [('09123456789', 613279, '')])

	def test_shared_can_target_a_different_body(self):
		self.run_command('--to', '09123456789', '--shared', '--body', '524')

		self.assertEqual(SHARED[0][1], 524)

	def test_shared_takes_its_default_body_from_settings(self):
		# Nothing in the command names a body id: it is read from
		# MELIPAYAMAK_BODY_ID, so rotating the template is an .env edit.
		with override_settings(MELIPAYAMAK_BODY_ID=524):
			self.run_command('--to', '09123456789', '--shared')

		self.assertEqual(SHARED[0][1], 524)

	def test_shared_without_a_recipient_is_rejected(self):
		with self.assertRaisesMessage(CommandError, '--to is required'):
			call_command('sms_send', '--shared', stdout=self.out)

		self.assertEqual(SHARED, [])

	def test_a_request_replays_the_real_notification_to_the_provider(self):
		request = self.make_request()

		self.run_command('--request', str(request.pk))

		self.assertEqual(SENT, [(
			'09120000097',
			'تاتامی پلاس: درخواست ارتباط از 09120000096. پیام: لطفاً تماس بگیرید',
		)])

	def test_check_reads_the_delivery_report_and_sends_nothing(self):
		output = self.run_command('--check', '42')

		self.assertEqual(SENT, [])
		self.assertEqual(OTP, [])
		self.assertEqual(DELIVERIES, [[42]])
		self.assertIn('تحویل داده شد', output)

	@override_settings(SMS_BACKEND='core.tests.TextOnlySMSBackend')
	def test_check_refuses_a_backend_that_cannot_report(self):
		with self.assertRaisesMessage(CommandError, 'cannot read delivery reports'):
			call_command('sms_send', '--check', '42', stdout=self.out)

	@override_settings(SMS_BACKEND='core.tests.FailingSMSBackend')
	def test_a_gateway_failure_is_a_clean_error_not_a_traceback(self):
		# The gateway answers 200 with an ارسال نشده body; that has to reach
		# the operator as one line, not as a stack trace.
		with self.assertRaisesMessage(CommandError, 'ارسال نشده'):
			call_command('sms_send', '--to', '09123456789', '--text', stdout=self.out)

	def test_two_kinds_of_message_at_once_is_rejected(self):
		with self.assertRaisesMessage(CommandError, 'Only one of'):
			call_command('sms_send', '--to', '09123456789', '--text', 'x', '--otp', stdout=self.out)

		self.assertEqual(SENT, [])
		self.assertEqual(OTP, [])

	def test_sending_without_saying_what_to_send_is_rejected(self):
		with self.assertRaisesMessage(CommandError, 'Say what to send'):
			call_command('sms_send', '--to', '09123456789', stdout=self.out)

	def test_a_text_without_a_recipient_is_rejected(self):
		with self.assertRaisesMessage(CommandError, '--to is required'):
			call_command('sms_send', '--text', stdout=self.out)

		self.assertEqual(SENT, [])

	def test_a_malformed_recipient_is_rejected_before_anything_is_sent(self):
		with self.assertRaisesMessage(CommandError, '09xxxxxxxxx'):
			call_command('sms_send', '--to', '12345', '--text', stdout=self.out)

		self.assertEqual(SENT, [])
