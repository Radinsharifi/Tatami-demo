import uuid

from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

# Test-only import: the template tag renders the assertion's digits the
# same way the page does.
from coaches.templatetags.persian import persian_digits
from accounts.sms import FakeSMSBackend

from .models import Provider, ServiceCategory, ServiceRequest
from .services import build_message, send_request_notification


class OtpOnlyBackend:
	"""A backend from before `send_text` existed: notification must degrade."""

	def send_otp(self, phone, code):
		pass


def new_key():
	"""A fresh idempotency key — one per POST that must become its own row."""
	return str(uuid.uuid4())


def make_user(phone='09120000030'):
	return get_user_model().objects.create_user(
		phone=phone,
		role='student',
		is_profile_complete=True,
	)


def make_category(slug='sports-medicine', **overrides):
	defaults = {'name': 'پزشکی ورزشی', 'slug': slug, 'is_active': True}
	defaults.update(overrides)
	return ServiceCategory.objects.create(**defaults)


def make_provider(category=None, **overrides):
	defaults = {
		'name': 'دکتر ورزشی',
		'phone': '02112345678',
		'specialty': 'پزشکی ورزشی',
		'short_description': 'آسیب‌های ورزشی',
		'is_active': True,
	}
	defaults.update(overrides)
	provider = Provider(**defaults, category=category)
	# The same `clean()` the admin form runs: phone normalization is a
	# model rule, so fixtures must go through it too.
	provider.full_clean()
	provider.save()
	return provider


class ProviderModelTests(TestCase):
	def test_phone_is_normalized_like_any_other_contact_number(self):
		# Persian digits reach the model within the 11-character column,
		# and `clean()` folds them into the canonical Latin form.
		provider = make_provider(phone='۰۹۱۲۰۰۰۰۰۰۰')

		self.assertEqual(provider.phone, '09120000000')

	def test_invalid_phone_is_rejected_by_model_clean(self):
		provider = Provider(name='مرکز', phone='123', specialty='ارتوپد')

		with self.assertRaises(ValidationError):
			provider.full_clean()

	def test_category_slug_is_required(self):
		category = ServiceCategory(name='دستهٔ بی‌اسلاگ')

		with self.assertRaises(ValidationError):
			category.full_clean()

	def test_deleting_a_category_keeps_its_providers(self):
		category = make_category()
		provider = make_provider(category=category)

		category.delete()

		provider.refresh_from_db()
		self.assertIsNone(provider.category)


class DirectoryTests(TestCase):
	def setUp(self):
		self.category = make_category()
		self.provider = make_provider(category=self.category)

	def test_directory_renders_and_lists_active_providers(self):
		response = self.client.get(reverse('providers:directory'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.provider.name)
		self.assertContains(response, self.provider.specialty)

	def test_directory_lists_categories_as_filters(self):
		response = self.client.get(reverse('providers:directory'))

		self.assertContains(response, self.category.name)
		self.assertContains(response, f'?category={self.category.slug}')

	def test_inactive_provider_never_appears(self):
		self.provider.is_active = False
		self.provider.save()

		response = self.client.get(reverse('providers:directory'))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, self.provider.name)
		self.assertContains(response, 'هنوز ارائه‌دهندهٔ فعالی ثبت نشده است.')

	def test_category_filter_shows_only_that_category(self):
		other_category = make_category(slug='nutrition', name='تغذیه')
		other_provider = make_provider(category=other_category, name='متخصص تغذیه')

		response = self.client.get(
			reverse('providers:directory'),
			{'category': self.category.slug},
		)

		self.assertContains(response, self.provider.name)
		self.assertNotContains(response, other_provider.name)

	def test_unknown_category_slug_shows_the_empty_state(self):
		response = self.client.get(
			reverse('providers:directory'),
			{'category': 'no-such-category'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'هنوز ارائه‌دهندهٔ فعالی ثبت نشده است.')

	def test_deactivated_category_is_not_browsable(self):
		self.category.is_active = False
		self.category.save()

		response = self.client.get(
			reverse('providers:directory'),
			{'category': self.category.slug},
		)

		self.assertNotContains(response, self.provider.name)

	def test_provider_without_a_category_still_appears(self):
		orphan = make_provider(name='متخصص بدون دسته', category=None)

		response = self.client.get(reverse('providers:directory'))

		self.assertContains(response, orphan.name)


class DirectorySearchTests(TestCase):
	"""`?q=` on the directory: narrows the list, composes with the
	category filter, and can never surface a deactivated row."""

	def setUp(self):
		self.category = make_category()
		self.provider = make_provider(category=self.category)
		self.other_category = make_category(slug='nutrition', name='تغذیه')
		self.other_provider = make_provider(
			category=self.other_category,
			name='دکتر تغذیه',
			specialty='رژیم درمانی',
		)

	def test_search_by_name_returns_that_provider(self):
		response = self.client.get(
			reverse('providers:directory'),
			{'q': 'دکتر تغذیه'},
		)

		self.assertEqual(response.status_code, 200)
		# Assert on the queryset, not the page: the input echoes `q`, so
		# the rendered page always contains the searched name anyway.
		self.assertEqual(list(response.context['providers']), [self.other_provider])
		self.assertNotContains(response, self.provider.name)

	def test_non_matching_search_shows_the_empty_state_not_a_404(self):
		response = self.client.get(
			reverse('providers:directory'),
			{'q': 'طب سنتی'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'هنوز ارائه‌دهندهٔ فعالی ثبت نشده است.')

	def test_search_and_category_filters_narrow_together(self):
		# `q` alone matches both doctors…
		both = self.client.get(reverse('providers:directory'), {'q': 'دکتر'})

		self.assertContains(both, self.provider.name)
		self.assertContains(both, self.other_provider.name)

		# …and the category filter then cuts the result down to one.
		narrowed = self.client.get(
			reverse('providers:directory'),
			{'q': 'دکتر', 'category': self.other_category.slug},
		)

		self.assertContains(narrowed, self.other_provider.name)
		self.assertNotContains(narrowed, self.provider.name)

	def test_unknown_category_shows_the_empty_state_even_with_a_search(self):
		response = self.client.get(
			reverse('providers:directory'),
			{'q': 'دکتر', 'category': 'no-such-category'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'هنوز ارائه‌دهندهٔ فعالی ثبت نشده است.')
		self.assertNotContains(response, self.provider.name)

	def test_a_deactivated_provider_never_appears_via_search(self):
		self.other_provider.is_active = False
		self.other_provider.save()

		# A `q` that matches the deactivated row by its exact name: the
		# queryset must come back empty even though the input echoes the
		# name back into the page.
		by_name = self.client.get(
			reverse('providers:directory'),
			{'q': 'دکتر تغذیه'},
		)

		self.assertEqual(by_name.status_code, 200)
		self.assertEqual(list(by_name.context['providers']), [])

		# A term the echo cannot fake on the page: nothing rendered may
		# be the deactivated row, only the empty state.
		by_part = self.client.get(
			reverse('providers:directory'),
			{'q': 'تغذیه'},
		)

		self.assertEqual(by_part.status_code, 200)
		self.assertNotContains(by_part, self.other_provider.name)
		self.assertContains(by_part, 'هنوز ارائه‌دهندهٔ فعالی ثبت نشده است.')

	def test_whitespace_only_search_behaves_like_no_search(self):
		response = self.client.get(reverse('providers:directory'), {'q': '   '})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context['query'], '')
		self.assertContains(response, self.provider.name)
		self.assertContains(response, self.other_provider.name)

	def test_an_over_long_search_is_ignored_like_no_search(self):
		# Past the 100-char cap the term is dropped outright, so the
		# full list comes back instead of a bounded `LIKE` on a giant
		# pattern (and never an error).
		response = self.client.get(
			reverse('providers:directory'),
			{'q': 'طب سنتی نیست ' * 12},
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context['query'], '')
		self.assertContains(response, self.provider.name)
		self.assertContains(response, self.other_provider.name)

	def test_search_matches_the_other_public_fields_too(self):
		provider = make_provider(
			category=make_category(slug='physio', name='فیزیوتراپی'),
			name='مرکز توانبخشی',
			specialty='بازیابی حرکتی',
			short_description='',
			address='تهران، خیابان ولیعصر، پلاک ۱۰',
			description='بازیابی پس از عمل جراحی زانو',
		)

		for term in ('توانبخشی', 'بازیابی حرکتی', 'ولیعصر', 'جراحی', 'فیزیوتراپی'):
			with self.subTest(term=term):
				response = self.client.get(reverse('providers:directory'), {'q': term})

				self.assertContains(response, provider.name)
				# None of these terms reaches either of the other rows.
				self.assertNotContains(response, self.provider.name)
				self.assertNotContains(response, self.other_provider.name)

	def test_the_search_input_renders_and_repopulates_the_submitted_query(self):
		response = self.client.get(reverse('providers:directory'), {'q': 'دکتر'})

		self.assertContains(response, 'type="search"')
		self.assertContains(response, 'name="q" value="دکتر"')
		self.assertEqual(response.context['query'], 'دکتر')

	def test_the_search_form_keeps_the_active_category(self):
		response = self.client.get(
			reverse('providers:directory'),
			{'category': self.category.slug, 'q': 'دکتر'},
		)

		self.assertContains(response, f'name="category" value="{self.category.slug}"')
		self.assertContains(response, 'name="q" value="دکتر"')


class DetailTests(TestCase):
	def setUp(self):
		self.provider = make_provider()

	def test_detail_renders_for_visitors(self):
		response = self.client.get(reverse('providers:detail', args=[self.provider.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.provider.name)
		self.assertContains(response, persian_digits(self.provider.phone))
		self.assertContains(response, 'درخواست ارتباط')

	def test_detail_hides_inactive_providers(self):
		self.provider.is_active = False
		self.provider.save()

		response = self.client.get(reverse('providers:detail', args=[self.provider.pk]))

		self.assertEqual(response.status_code, 404)

	def test_guests_see_a_login_link_instead_of_the_form(self):
		response = self.client.get(reverse('providers:detail', args=[self.provider.pk]))

		self.assertContains(response, 'ابتدا وارد حساب کاربری شوید')
		self.assertNotContains(response, 'name="phone"')

	def test_signed_in_users_get_the_request_form(self):
		self.client.force_login(make_user())

		response = self.client.get(reverse('providers:detail', args=[self.provider.pk]))

		self.assertContains(response, 'name="phone"')
		self.assertContains(response, 'name="message"')

	def test_detail_renders_a_hidden_idempotency_key_for_signed_in_users(self):
		self.client.force_login(make_user())

		response = self.client.get(reverse('providers:detail', args=[self.provider.pk]))

		# The page mints a real UUID the POST can carry back.
		key = str(response.context['idempotency_key'])
		uuid.UUID(key)
		self.assertContains(response, f'name="idempotency_key" value="{key}"')


@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
class RequestFlowTests(TestCase):
	def setUp(self):
		FakeSMSBackend.texts.clear()
		self.provider = make_provider()
		self.user = make_user()
		self.url = reverse('providers:request_contact', args=[self.provider.pk])

	def test_guests_are_sent_to_login(self):
		response = self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': new_key()},
		)

		self.assertRedirects(
			response,
			f"{reverse('phone_auth:login')}?next={self.url}",
		)
		self.assertEqual(ServiceRequest.objects.count(), 0)

	def test_valid_request_is_stored_and_texted_to_the_provider(self):
		self.client.force_login(self.user)

		response = self.client.post(
			self.url,
			{
				'phone': '۰۹۱۲۰۰۰۰۰۳۰',
				'message': ' وقت پنجشنبه را می‌خواهم.',
				'idempotency_key': new_key(),
			},
			follow=True,
		)

		self.assertContains(response, 'درخواست شما ثبت شد')
		service_request = ServiceRequest.objects.get()
		self.assertEqual(service_request.provider, self.provider)
		self.assertEqual(service_request.requester, self.user)
		self.assertEqual(service_request.phone, '09120000030')
		self.assertEqual(service_request.status, ServiceRequest.Status.NEW)
		self.assertTrue(service_request.notified)
		# The SMS went to the *provider's* number, not the visitor's.
		self.assertEqual(len(FakeSMSBackend.texts), 1)
		to_phone, body = FakeSMSBackend.texts[0]
		self.assertEqual(to_phone, self.provider.phone)
		self.assertIn('09120000030', body)
		self.assertIn('وقت پنجشنبه', body)

	def test_invalid_phone_re_renders_with_an_error_and_creates_nothing(self):
		self.client.force_login(self.user)

		response = self.client.post(
			self.url,
			{'phone': '123', 'message': '', 'idempotency_key': new_key()},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'شمارهٔ همراه باید با قالب')
		self.assertEqual(ServiceRequest.objects.count(), 0)
		self.assertEqual(FakeSMSBackend.texts, [])

	def test_requests_cannot_target_an_inactive_provider(self):
		self.provider.is_active = False
		self.provider.save()
		self.client.force_login(self.user)

		response = self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': new_key()},
		)

		self.assertEqual(response.status_code, 404)
		self.assertEqual(ServiceRequest.objects.count(), 0)

	def test_message_is_optional(self):
		self.client.force_login(self.user)

		response = self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': new_key()},
			follow=True,
		)

		self.assertContains(response, 'درخواست شما ثبت شد')
		self.assertEqual(ServiceRequest.objects.get().message, '')

	def test_pasted_international_format_is_stored_nationally(self):
		self.client.force_login(self.user)

		self.client.post(
			self.url,
			{'phone': '+98912 000 0030', 'idempotency_key': new_key()},
			follow=True,
		)

		self.assertEqual(ServiceRequest.objects.get().phone, '09120000030')

	def test_the_same_idempotency_key_creates_one_request_and_one_sms(self):
		self.client.force_login(self.user)
		payload = {
			'phone': '09120000030',
			'message': 'وقت شنبه را می‌خواهم',
			'idempotency_key': new_key(),
		}

		first = self.client.post(self.url, payload, follow=True)
		second = self.client.post(self.url, payload, follow=True)

		# A duplicate click gets the identical success reply, but only
		# one row is stored and only one text leaves for the provider.
		self.assertContains(first, 'درخواست شما ثبت شد')
		self.assertContains(second, 'درخواست شما ثبت شد')
		self.assertEqual(ServiceRequest.objects.count(), 1)
		self.assertEqual(len(FakeSMSBackend.texts), 1)

	def test_a_fresh_idempotency_key_creates_a_second_request_and_sms(self):
		self.client.force_login(self.user)

		self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': new_key()},
			follow=True,
		)
		self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': new_key()},
			follow=True,
		)

		self.assertEqual(ServiceRequest.objects.count(), 2)
		self.assertEqual(len(FakeSMSBackend.texts), 2)

	def test_a_post_without_a_usable_key_creates_nothing_and_re_renders_a_key(self):
		self.client.force_login(self.user)

		# Missing key.
		response = self.client.post(self.url, {'phone': '09120000030'})

		self.assertEqual(response.status_code, 200)
		self.assertIn('idempotency_key', response.context['form'].errors)
		self.assertEqual(ServiceRequest.objects.count(), 0)
		self.assertEqual(FakeSMSBackend.texts, [])
		self.assertContains(response, 'name="idempotency_key"')

		# Malformed key.
		response = self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': 'not-a-uuid'},
		)

		self.assertEqual(response.status_code, 200)
		self.assertIn('idempotency_key', response.context['form'].errors)
		self.assertEqual(ServiceRequest.objects.count(), 0)
		self.assertEqual(FakeSMSBackend.texts, [])
		self.assertContains(response, 'name="idempotency_key"')

	def test_a_bad_phone_keeps_the_submitted_key_for_the_corrected_retry(self):
		self.client.force_login(self.user)
		key = new_key()

		response = self.client.post(
			self.url,
			{'phone': '123', 'idempotency_key': key},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, f'name="idempotency_key" value="{key}"')

		# The corrected resubmit reuses that key, so it still collapses
		# into exactly one request and one SMS.
		self.client.post(
			self.url,
			{'phone': '09120000030', 'idempotency_key': key},
			follow=True,
		)

		self.assertEqual(ServiceRequest.objects.count(), 1)
		self.assertEqual(len(FakeSMSBackend.texts), 1)


@override_settings(SMS_BACKEND='')
class MissingGatewayTests(TestCase):
	"""The deployment has no real SMS key: a request must still be kept."""

	def setUp(self):
		self.provider = make_provider()
		self.user = make_user()

	def test_request_is_stored_with_notified_false_and_the_user_is_told(self):
		self.client.force_login(self.user)

		response = self.client.post(
			reverse('providers:request_contact', args=[self.provider.pk]),
			{'phone': '09120000030', 'idempotency_key': new_key()},
			follow=True,
		)

		self.assertContains(response, 'درخواست شما ثبت شد')
		service_request = ServiceRequest.objects.get()
		self.assertFalse(service_request.notified)
		self.assertEqual(service_request.requester, self.user)


@override_settings(SMS_BACKEND='providers.tests.OtpOnlyBackend')
class NotificationFallbackTests(TestCase):
	def test_backend_without_send_text_returns_false(self):
		service_request = ServiceRequest.objects.create(
			provider=make_provider(),
			phone='09120000030',
		)

		self.assertFalse(send_request_notification(service_request))
		service_request.refresh_from_db()
		self.assertFalse(service_request.notified)

	def test_message_carries_the_request_details(self):
		service_request = ServiceRequest.objects.create(
			provider=make_provider(),
			phone='09120000030',
			message='رزرو برای شنبه',
		)

		body = build_message(service_request)

		self.assertIn('تاتامی پلاس', body)
		self.assertIn('09120000030', body)
		self.assertIn('رزرو برای شنبه', body)


# Speaks both routes so the preference between them can be observed, and
# mirrors the live backend by refusing to send without a configured body.
SHARED_SENT = []
SHARED_TEXTS = []


class TemplateBackend:
	def send_shared(self, phone, body_id=None, arg=''):
		body_id = body_id or settings.MELIPAYAMAK_BODY_ID
		if not body_id:
			raise ImproperlyConfigured('MeliPayamak body template is not configured.')
		SHARED_SENT.append((phone, arg))
		return [1]

	def send_text(self, phone, message):
		SHARED_TEXTS.append((phone, message))
		return [2]


@override_settings(SMS_BACKEND='providers.tests.TemplateBackend', MELIPAYAMAK_BODY_ID=613279)
class SharedTemplateTests(TestCase):
	"""The provider notification goes out as an approved template."""

	def setUp(self):
		SHARED_SENT.clear()
		SHARED_TEXTS.clear()
		self.provider = make_provider()
		self.request = ServiceRequest.objects.create(
			provider=self.provider,
			phone='09120000031',
		)

	def test_the_requesters_number_is_the_templates_placeholder(self):
		# Only the requester's phone travels: the wording itself lives in
		# the console, pre-approved, which is the point of the route.
		self.assertTrue(send_request_notification(self.request))

		self.assertEqual(SHARED_SENT, [(self.provider.phone, '09120000031')])
		self.assertEqual(SHARED_TEXTS, [])

	def test_a_missing_body_falls_back_to_the_readable_text(self):
		# An unconfigured template must not cost the notification: the
		# readable free-text route still carries it.
		with override_settings(MELIPAYAMAK_BODY_ID=0):
			self.assertTrue(send_request_notification(self.request))

		self.assertEqual(SHARED_SENT, [])
		self.assertEqual(len(SHARED_TEXTS), 1)
		self.assertIn('09120000031', SHARED_TEXTS[0][1])


class AdminTests(TestCase):
	def setUp(self):
		self.provider = make_provider()
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000099',
		)

	def test_provider_list_is_reachable_for_the_team(self):
		self.client.force_login(self.staff)

		response = self.client.get(reverse('admin:providers_provider_changelist'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.provider.name)

	def test_deactivating_a_provider_hides_it_from_the_site(self):
		self.client.force_login(self.staff)

		self.client.post(
			reverse('admin:providers_provider_change', args=[self.provider.pk]),
			{
				'name': self.provider.name,
				'category': '',
				'specialty': self.provider.specialty,
				'short_description': self.provider.short_description,
				'description': '',
				'phone': self.provider.phone,
				'address': '',
				'website': '',
				'is_active': '',
				'_save': 'ذخیره',
			},
		)

		self.provider.refresh_from_db()
		self.assertFalse(self.provider.is_active)
		# Assert on the link, not the name: the admin's success message
		# (still in the client's cookie) quotes the provider's name too.
		self.assertNotContains(
			self.client.get(reverse('providers:directory')),
			reverse('providers:detail', args=[self.provider.pk]),
		)

	def test_requests_cannot_be_created_by_hand_in_admin(self):
		self.client.force_login(self.staff)

		response = self.client.get(reverse('admin:providers_servicerequest_add'))

		# `has_add_permission` is False, so the add page never opens.
		self.assertEqual(response.status_code, 403)

	@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
	def test_resend_action_texts_a_request_that_never_left(self):
		FakeSMSBackend.texts.clear()
		service_request = ServiceRequest.objects.create(
			provider=self.provider,
			phone='09120000030',
			notified=False,
		)
		self.client.force_login(self.staff)

		response = self.client.post(
			reverse('admin:providers_servicerequest_changelist'),
			{
				'action': 'resend_notification',
				'_selected_action': [str(service_request.pk)],
			},
			follow=True,
		)

		service_request.refresh_from_db()
		self.assertTrue(service_request.notified)
		self.assertEqual(len(FakeSMSBackend.texts), 1)
		self.assertContains(response, '1 پیامک ارسال شد')

	@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
	def test_resend_action_never_repeats_a_text_that_already_left(self):
		FakeSMSBackend.texts.clear()
		service_request = ServiceRequest.objects.create(
			provider=self.provider,
			phone='09120000030',
			notified=True,
		)
		self.client.force_login(self.staff)

		response = self.client.post(
			reverse('admin:providers_servicerequest_changelist'),
			{
				'action': 'resend_notification',
				'_selected_action': [str(service_request.pk)],
			},
			follow=True,
		)

		service_request.refresh_from_db()
		self.assertTrue(service_request.notified)
		self.assertEqual(FakeSMSBackend.texts, [])
		self.assertContains(response, '1 قبلاً ارسال شده بود')

	@override_settings(SMS_BACKEND='providers.tests.OtpOnlyBackend')
	def test_resend_action_reports_a_dead_backend_without_raising(self):
		# No `send_text` on this backend: the action must degrade into a
		# Persian count instead of a 500, leaving the row for the next try.
		service_request = ServiceRequest.objects.create(
			provider=self.provider,
			phone='09120000030',
			notified=False,
		)
		self.client.force_login(self.staff)

		response = self.client.post(
			reverse('admin:providers_servicerequest_changelist'),
			{
				'action': 'resend_notification',
				'_selected_action': [str(service_request.pk)],
			},
			follow=True,
		)

		service_request.refresh_from_db()
		self.assertFalse(service_request.notified)
		self.assertContains(response, '1 ناموفق بود')
