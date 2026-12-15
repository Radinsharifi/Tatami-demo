import io
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.contrib.auth.models import Group
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
import jdatetime
from PIL import Image
import requests

from .auth_services import send_otp
from .models import OTPCode, SignupLead, StudentProfile
from .phone import normalize_iranian_phone
from .profile_completion import breakdown, percent
from .profile_facts import facts
from .sms import FakeSMSBackend, MeliPayamakError, MeliPayamakSMSBackend


class UserRoleTests(TestCase):
	def test_new_user_defaults_to_student(self):
		user = get_user_model().objects.create_user(username='new-student', password='test-password')
		user.refresh_from_db()

		self.assertEqual(user.role, get_user_model().Role.STUDENT)
		self.assertIsInstance(user.date_joined, jdatetime.datetime)

	def test_coach_role_can_be_assigned(self):
		user = get_user_model().objects.create_user(
			username='new-coach',
			password='test-password',
			role=get_user_model().Role.COACH,
		)

		self.assertEqual(user.role, get_user_model().Role.COACH)

	def test_gym_role_can_be_assigned(self):
		user = get_user_model().objects.create_user(
			username='new-gym',
			password='test-password',
			role=get_user_model().Role.GYM,
		)

		self.assertEqual(user.role, get_user_model().Role.GYM)


@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
class AuthenticationFlowTests(TestCase):
	phone = '09123456789'

	def setUp(self):
		cache.clear()
		FakeSMSBackend.messages.clear()

	def request_code(self, phone=None, role='student', next_url=''):
		return self.client.post(reverse('phone_auth:sms_login'), {
			'phone': phone or self.phone,
			'role': role,
			'next_url': next_url,
		})

	def verify_latest_code(self):
		phone, code = FakeSMSBackend.messages[-1]
		return self.client.post(reverse('phone_auth:verify_otp'), {'code': code})

	def test_phone_normalization_accepts_iranian_dialing_formats(self):
		self.assertEqual(normalize_iranian_phone('+98 912 345 6789'), self.phone)
		self.assertEqual(normalize_iranian_phone('۰۹۱۲۳۴۵۶۷۸۹'), self.phone)

	def test_login_page_renders_and_keeps_a_safe_next_target(self):
		response = self.client.get(reverse('phone_auth:login'), {'next': '/store/cart/'})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'name="next_url"')
		self.assertContains(response, 'value="/store/cart/"')

	def test_new_phone_is_created_only_after_valid_otp(self):
		response = self.request_code(role='coach')
		self.assertRedirects(response, reverse('phone_auth:verify_otp'))
		self.assertFalse(get_user_model().objects.filter(phone=self.phone).exists())

		otp = OTPCode.objects.get(phone=self.phone)
		code_phone, code = FakeSMSBackend.messages[-1]
		self.assertEqual(code_phone, self.phone)
		self.assertNotEqual(otp.code_hash, code)
		self.assertTrue(otp.verify(code))

		response = self.verify_latest_code()
		self.assertRedirects(response, reverse('phone_auth:complete_profile'))
		user = get_user_model().objects.get(phone=self.phone)
		self.assertEqual(user.username, self.phone)
		self.assertEqual(user.role, get_user_model().Role.COACH)
		self.assertFalse(user.has_usable_password())
		self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

	def test_gym_signup_is_created_with_the_gym_role(self):
		self.request_code(role='gym')
		response = self.verify_latest_code()
		self.assertRedirects(response, reverse('phone_auth:complete_profile'))
		user = get_user_model().objects.get(phone=self.phone)
		self.assertEqual(user.role, get_user_model().Role.GYM)

	@override_settings(
		COACH_SIGNUP_SMS_PHONES=['+98 912 000 0001', '۰۹۱۲۰۰۰۰۰۰۲'],
		COACH_SIGNUP_SMS_BACKEND='accounts.sms.MeliPayamakSMSBackend',
	)
	def test_coach_signup_notifies_each_recipient_once_after_otp_verification(self):
		with mock.patch.object(MeliPayamakSMSBackend, 'send_text', autospec=True) as send_text:
			self.request_code(role='coach')
			send_text.assert_not_called()
			with self.captureOnCommitCallbacks(execute=True):
				self.assertRedirects(self.verify_latest_code(), reverse('phone_auth:complete_profile'))
				send_text.assert_not_called()

			self.client.logout()
			cache.clear()
			self.request_code(role='coach')
			with self.captureOnCommitCallbacks(execute=True):
				self.assertRedirects(self.verify_latest_code(), reverse('phone_auth:complete_profile'))

			message = f'کاربر ( مربی) در وبسایت با شماره {self.phone} ثبت نام کرد'
			self.assertEqual(send_text.call_args_list, [
				mock.call(mock.ANY, '09120000001', message),
				mock.call(mock.ANY, '09120000002', message),
			])

	def test_sms_login_keeps_any_declared_role(self):
		response = self.client.get(reverse('phone_auth:sms_login'), {'role': 'gym'})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context['form']['role'].value(), 'gym')

	def test_sms_login_falls_back_to_student_for_an_unknown_role(self):
		response = self.client.get(reverse('phone_auth:sms_login'), {'role': 'visitor'})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context['form']['role'].value(), 'student')

	def test_invalid_code_attempts_are_persisted_and_code_is_consumed(self):
		self.request_code()
		otp = OTPCode.objects.get(phone=self.phone)

		for _ in range(5):
			response = self.client.post(reverse('phone_auth:verify_otp'), {'code': '00000'})
			self.assertEqual(response.status_code, 200)

		otp.refresh_from_db()
		self.assertEqual(otp.attempts, 5)
		self.assertTrue(otp.is_used)
		self.assertFalse(get_user_model().objects.filter(phone=self.phone).exists())

	def test_expired_code_is_consumed_without_creating_user(self):
		self.request_code()
		otp = OTPCode.objects.get(phone=self.phone)
		otp.expires_at = timezone.now() - timedelta(seconds=1)
		otp.save(update_fields=['expires_at'])

		self.verify_latest_code()

		otp.refresh_from_db()
		self.assertTrue(otp.is_used)
		self.assertFalse(get_user_model().objects.filter(phone=self.phone).exists())

	def test_phone_cooldown_limits_resend(self):
		self.request_code()
		response = self.client.post(reverse('phone_auth:send_otp'))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(OTPCode.objects.filter(phone=self.phone).count(), 1)

	def test_profile_completion_preserves_safe_next_destination(self):
		self.request_code(next_url='/store/')
		response = self.verify_latest_code()
		self.assertRedirects(response, reverse('phone_auth:complete_profile'))

		response = self.client.post(reverse('phone_auth:complete_profile'), {
			'name': 'هنرجوی آزمایشی',
			'city': 'کرج',
			'role': 'student',
			'password': 'Safe-Training-Password-914!',
			'password_confirm': 'Safe-Training-Password-914!',
		})

		self.assertRedirects(response, '/store/')
		user = get_user_model().objects.get(phone=self.phone)
		self.assertTrue(user.is_profile_complete)
		self.assertEqual(user.city, 'کرج')
		self.assertTrue(user.has_usable_password())
		self.assertTrue(user.check_password('Safe-Training-Password-914!'))

	def test_completing_the_profile_keeps_the_user_signed_in(self):
		# Changing the password invalidates the session hash stored at OTP
		# verification; without a fresh login the next request logs the user
		# out and they land back on the login page.
		self.request_code()
		self.verify_latest_code()

		response = self.client.post(reverse('phone_auth:complete_profile'), {
			'name': 'هنرجوی آزمایشی',
			'city': 'کرج',
			'role': 'student',
			'password': 'Safe-Training-Password-914!',
			'password_confirm': 'Safe-Training-Password-914!',
		})

		self.assertRedirects(response, reverse('account'))
		response = self.client.get(reverse('account'))
		self.assertTrue(response.wsgi_request.user.is_authenticated)

	def test_setting_a_password_keeps_the_user_signed_in(self):
		# Same session-hash trap as profile completion: the password changes
		# while the user is signed in, so the view has to log them in again.
		get_user_model().objects.create_user(phone=self.phone)
		self.request_code()
		response = self.verify_latest_code()
		self.assertRedirects(response, reverse('phone_auth:set_password'))

		response = self.client.post(reverse('phone_auth:set_password'), {
			'password': 'Safe-Training-Password-914!',
			'password_confirm': 'Safe-Training-Password-914!',
		})

		self.assertRedirects(response, reverse('account'))
		response = self.client.get(reverse('account'))
		self.assertTrue(response.wsgi_request.user.is_authenticated)

	def test_existing_phone_account_keeps_its_role(self):
		user = get_user_model().objects.create_user(
			phone=self.phone,
			role=get_user_model().Role.STUDENT,
			is_profile_complete=True,
			password='Existing-Password-914!',
		)
		self.request_code(role='coach')

		response = self.verify_latest_code()

		self.assertRedirects(response, reverse('account'))
		user.refresh_from_db()
		self.assertEqual(user.pk, int(self.client.session['_auth_user_id']))
		self.assertEqual(user.role, get_user_model().Role.STUDENT)

	def test_legacy_phone_less_staff_can_still_authenticate_by_username(self):
		staff = get_user_model().objects.create_user(
			username='legacy-staff',
			password='Existing-Admin-Password-914!',
			is_staff=True,
		)

		self.assertIsNone(staff.phone)
		self.assertEqual(
			authenticate(username='legacy-staff', password='Existing-Admin-Password-914!'),
			staff,
		)

	def test_logout_remains_post_only_and_clears_session(self):
		self.request_code()
		self.verify_latest_code()
		response = self.client.post('/accounts/logout/')

		self.assertRedirects(response, '/')
		self.assertNotIn('_auth_user_id', self.client.session)


@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
class PasswordLoginTests(TestCase):
	phone = '09123456780'
	password = 'Safe-Training-Password-914!'

	def setUp(self):
		cache.clear()
		FakeSMSBackend.messages.clear()

	def make_member(self, with_password=True):
		return get_user_model().objects.create_user(
			phone=self.phone,
			role=get_user_model().Role.STUDENT,
			is_profile_complete=True,
			password=self.password if with_password else None,
		)

	def test_login_page_defaults_to_password(self):
		response = self.client.get(reverse('phone_auth:login'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'ورود با رمز عبور')
		self.assertContains(response, 'name="password"')

	def test_member_signs_in_without_an_sms(self):
		self.make_member()

		response = self.client.post(reverse('phone_auth:login'), {
			'phone': self.phone,
			'password': self.password,
		})

		self.assertRedirects(response, reverse('account'))
		self.assertEqual(FakeSMSBackend.messages, [])

	def test_wrong_password_does_not_log_in(self):
		self.make_member()

		response = self.client.post(reverse('phone_auth:login'), {
			'phone': self.phone,
			'password': 'Wrong-Password-914!',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'درست نیست')
		self.assertNotIn('_auth_user_id', self.client.session)

	def test_account_without_a_password_is_told_to_use_sms(self):
		self.make_member(with_password=False)

		response = self.client.post(reverse('phone_auth:login'), {
			'phone': self.phone,
			'password': 'anything',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'هنوز رمز عبور ندارد')

	def test_legacy_member_sets_a_password_after_sms_login(self):
		self.make_member(with_password=False)

		self.client.post(reverse('phone_auth:sms_login'), {'phone': self.phone, 'role': 'student'})
		_, code = FakeSMSBackend.messages[-1]
		response = self.client.post(reverse('phone_auth:verify_otp'), {'code': code})

		self.assertRedirects(response, reverse('phone_auth:set_password'))

		response = self.client.post(reverse('phone_auth:set_password'), {
			'password': self.password,
			'password_confirm': self.password,
		})

		self.assertRedirects(response, reverse('account'))
		user = get_user_model().objects.get(phone=self.phone)
		self.assertTrue(user.check_password(self.password))

	def test_forgot_password_reset_sets_a_new_password_and_signs_in(self):
		user = self.make_member()

		response = self.client.post(reverse('phone_auth:password_reset'), {'phone': self.phone})
		self.assertRedirects(response, reverse('phone_auth:password_reset_confirm'))

		_, code = FakeSMSBackend.messages[-1]
		response = self.client.post(reverse('phone_auth:password_reset_confirm'), {
			'code': code,
			'password': 'Another-Safe-Password-915!',
			'password_confirm': 'Another-Safe-Password-915!',
		})

		self.assertRedirects(response, reverse('account'))
		user.refresh_from_db()
		self.assertTrue(user.check_password('Another-Safe-Password-915!'))
		self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

	def test_reset_never_creates_an_account_for_an_unknown_phone(self):
		self.client.post(reverse('phone_auth:password_reset'), {'phone': '09120000099'})
		_, code = FakeSMSBackend.messages[-1]

		response = self.client.post(reverse('phone_auth:password_reset_confirm'), {
			'code': code,
			'password': self.password,
			'password_confirm': self.password,
		})

		self.assertEqual(response.status_code, 200)
		self.assertFalse(get_user_model().objects.filter(phone='09120000099').exists())

	def test_complete_profile_requires_a_matching_password(self):
		user = get_user_model().objects.create_user(
			phone='09120000098',
			is_profile_complete=False,
		)
		self.client.force_login(user)

		response = self.client.post(reverse('phone_auth:complete_profile'), {
			'name': 'بدون رمز',
			'city': 'تهران',
			'role': 'student',
			'password': self.password,
			'password_confirm': 'Other-Password-914!',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'یکسان نیستند')


class CoachSignupLeadTests(TestCase):
	def test_new_coach_account_creates_one_open_lead(self):
		user = get_user_model().objects.create_user(
			phone='09120000001',
			is_profile_complete=False,
			role=get_user_model().Role.COACH,
		)

		lead = SignupLead.objects.get(user=user)

		self.assertEqual(lead.status, SignupLead.Status.NEW)
		self.assertEqual(lead.assigned_to, None)
		self.assertEqual(SignupLead.objects.filter(user=user).count(), 1)

	def test_student_account_does_not_create_call_center_lead(self):
		user = get_user_model().objects.create_user(phone='09120000002')

		self.assertFalse(SignupLead.objects.filter(user=user).exists())

	def test_lead_admin_is_hidden_from_non_call_center_user(self):
		staff = get_user_model().objects.create_user(
			username='unassigned-staff',
			password='Existing-Admin-Password-914!',
			is_staff=True,
		)
		self.client.force_login(staff)

		response = self.client.get(reverse('admin:accounts_signuplead_changelist'))

		self.assertEqual(response.status_code, 403)

	def test_call_center_member_can_manage_leads_and_see_new_count(self):
		coach = get_user_model().objects.create_user(
			phone='09120000003',
			role=get_user_model().Role.COACH,
		)
		operator = get_user_model().objects.create_user(
			username='call-agent',
			password='Existing-Admin-Password-914!',
			is_staff=True,
		)
		group, _ = Group.objects.get_or_create(name='call_center')
		operator.groups.add(group)
		self.client.force_login(operator)

		response = self.client.get(reverse('admin:accounts_signuplead_changelist'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'سرنخ‌های جدید مربی: 1')
		self.assertContains(response, coach.phone)


class UserDeletionTests(TestCase):
	def test_admin_can_delete_a_coach_together_with_its_lead(self):
		# Regression: the lead admin used to refuse every delete, and Django
		# checks that permission for each cascaded object too — which made
		# coach accounts impossible to delete from the admin.
		staff = get_user_model().objects.create_superuser(
			phone='09120000180',
			password='Safe-Training-Password-914!',
		)
		coach = get_user_model().objects.create_user(
			phone='09120000181',
			role=get_user_model().Role.COACH,
		)
		self.assertTrue(SignupLead.objects.filter(user=coach).exists())
		self.client.force_login(staff)

		url = reverse('admin:accounts_user_delete', args=[coach.pk])
		self.assertEqual(self.client.get(url).status_code, 200)

		response = self.client.post(url, {'post': 'yes'})

		self.assertRedirects(response, reverse('admin:accounts_user_changelist'))
		self.assertFalse(get_user_model().objects.filter(phone='09120000181').exists())
		self.assertFalse(SignupLead.objects.filter(user__phone='09120000181').exists())

	def test_a_call_center_member_without_user_delete_rights_cannot_delete_a_lead(self):
		# Leads follow user deletion: the permission mirrors deleting the
		# account the lead belongs to, nothing more.
		coach = get_user_model().objects.create_user(
			phone='09120000182',
			role=get_user_model().Role.COACH,
		)
		lead = SignupLead.objects.get(user=coach)
		operator = get_user_model().objects.create_user(
			phone='09120000183',
			is_staff=True,
		)
		group, _ = Group.objects.get_or_create(name='call_center')
		operator.groups.add(group)
		self.client.force_login(operator)

		response = self.client.get(reverse('admin:accounts_signuplead_delete', args=[lead.pk]))

		self.assertEqual(response.status_code, 403)


class AccountPageTests(TestCase):
	def test_guest_still_sees_the_role_chooser(self):
		response = self.client.get(reverse('account'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'مسیرت را انتخاب کن')

	def test_student_page_renders_the_quick_links(self):
		user = get_user_model().objects.create_user(
			phone='09120000010',
			first_name='هنرجوی آزمایشی',
			is_profile_complete=True,
		)
		self.client.force_login(user)

		response = self.client.get(reverse('account'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'هنرجوی آزمایشی')
		self.assertContains(response, reverse('orders:list'))
		self.assertContains(response, reverse('gems:history'))
		self.assertContains(response, reverse('club:course_list'))

	def test_phone_is_shown_when_no_name_is_set(self):
		user = get_user_model().objects.create_user(
			phone='09120000011',
			is_profile_complete=True,
		)
		self.client.force_login(user)

		response = self.client.get(reverse('account'))

		self.assertContains(response, '۰۹۱۲۰۰۰۰۰۱۱')  # Persian digits of the phone

	def test_coach_dashboard_uses_the_shared_card_grid(self):
		user = get_user_model().objects.create_user(
			phone='09120000012',
			role=get_user_model().Role.COACH,
			is_profile_complete=True,
		)
		self.client.force_login(user)

		response = self.client.get(reverse('account'))

		# The same card grid every role gets, plus the coach's own cards.
		self.assertContains(response, 'account-grid')
		self.assertContains(response, reverse('coach_panel:course_list'))
		self.assertContains(response, reverse('coach_students:list'))
		self.assertContains(response, reverse('coaches:portfolio'))
		self.assertContains(response, 'هنرجو ثبت‌شده')
		self.assertContains(response, reverse('gems:history'))
		self.assertContains(response, reverse('quiz:history'))

	def test_gym_dashboard_uses_the_shared_card_grid(self):
		user = get_user_model().objects.create_user(
			phone='09120000013',
			role=get_user_model().Role.GYM,
			is_profile_complete=True,
		)
		self.client.force_login(user)

		response = self.client.get(reverse('account'))

		self.assertContains(response, 'account-grid')
		self.assertContains(response, reverse('gyms:create'))
		self.assertContains(response, 'ساخت باشگاه')
		self.assertContains(response, reverse('gems:history'))
		self.assertContains(response, reverse('quiz:history'))


class ProfileEditPageTests(TestCase):
	phone = '09120000030'
	password = 'Safe-Training-Password-914!'

	def make_user(self, phone=None, **extra):
		extra.setdefault('password', self.password)
		extra.setdefault('is_profile_complete', True)
		extra.setdefault('role', get_user_model().Role.STUDENT)
		return get_user_model().objects.create_user(phone=phone or self.phone, **extra)

	def make_image(self):
		buffer = io.BytesIO()
		Image.new('RGB', (4, 4), (200, 30, 30)).save(buffer, format='PNG')
		return SimpleUploadedFile('avatar.png', buffer.getvalue(), content_type='image/png')

	def upload_avatar(self, user):
		"""POST an avatar and return its stored name, cleaning the file up."""
		self.client.post(reverse('account_profile'), {
			'first_name': '',
			'city': '',
			'image': self.make_image(),
		})
		stored = get_user_model().objects.get(pk=user.pk).image.name
		if stored:
			self.addCleanup(default_storage.delete, stored)
		return stored

	def test_profile_page_renders_for_a_signed_in_student(self):
		user = self.make_user(first_name='هنرجوی آزمایشی', city='کرج')
		self.client.force_login(user)

		response = self.client.get(reverse('account_profile'))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'accounts/profile.html')
		self.assertContains(response, 'هنرجوی آزمایشی')
		self.assertContains(response, 'کرج')
		self.assertContains(response, 'درصد تکمیل پروفایل')
		# The form exposes no account id, so nothing in it can retarget a save.
		self.assertNotContains(response, 'name="id"')
		self.assertNotContains(response, 'name="user"')
		# Two of six points: name and city, but no image and no student
		# fields yet.
		self.assertEqual(response.context['completion_percent'], 33)
		self.assertEqual(len(response.context['completion_rows']), 2)

	def test_the_profile_page_names_the_missing_fields(self):
		# Nothing filled in: every common field and every student field is
		# still empty, and the page must say which ones (P-F01).
		user = self.make_user(phone='09120000035')
		self.client.force_login(user)

		response = self.client.get(reverse('account_profile'))

		self.assertContains(response, 'فیلدهای ناقص')
		self.assertEqual(
			response.context['completion_missing'],
			['نام', 'شهر', 'تصویر', 'رشته', 'سطح', 'کمربند'],
		)

	def test_guest_is_sent_to_login_with_next_preserved(self):
		response = self.client.get(reverse('account_profile'))

		expected = f"{reverse('phone_auth:login')}?{urlencode({'next': reverse('account_profile')})}"
		self.assertRedirects(response, expected)

	def test_account_page_links_to_the_profile_editor(self):
		user = self.make_user(phone='09120000032')
		self.client.force_login(user)

		response = self.client.get(reverse('account'))

		self.assertContains(response, reverse('account_profile'))

	def test_post_saves_first_name_and_city(self):
		user = self.make_user()
		self.client.force_login(user)

		response = self.client.post(reverse('account_profile'), {
			'first_name': 'نام تازه',
			'city': 'اصفهان',
		})

		self.assertRedirects(response, reverse('account'))
		fresh = get_user_model().objects.get(pk=user.pk)
		self.assertEqual(fresh.first_name, 'نام تازه')
		self.assertEqual(fresh.city, 'اصفهان')

	def test_image_upload_is_saved_and_displayed(self):
		user = self.make_user()
		self.client.force_login(user)

		stored = self.upload_avatar(user)

		self.assertTrue(stored.startswith('avatars/'))
		response = self.client.get(reverse('account_profile'))
		self.assertContains(response, 'avatars/')

	def test_clearing_the_image_empties_the_field(self):
		user = self.make_user()
		self.client.force_login(user)
		self.assertTrue(self.upload_avatar(user))

		response = self.client.post(reverse('account_profile'), {
			'first_name': '',
			'city': '',
			'image-clear': 'on',
		})

		self.assertRedirects(response, reverse('account'))
		self.assertFalse(get_user_model().objects.get(pk=user.pk).image.name)

	def test_student_fields_persist_across_logout_and_login(self):
		user = self.make_user()
		self.client.force_login(user)

		response = self.client.post(reverse('account_profile'), {
			'first_name': 'نام تازه',
			'city': 'اصفهان',
			'discipline': 'جودو',
			'level': 'پیشرفته',
			'belt': 'مشکی',
		})
		self.assertRedirects(response, reverse('account'))
		self.client.logout()

		self.assertTrue(self.client.login(phone=self.phone, password=self.password))
		profile = StudentProfile.objects.get(user=get_user_model().objects.get(pk=user.pk))
		self.assertEqual(profile.discipline, 'جودو')
		self.assertEqual(profile.level, 'پیشرفته')
		self.assertEqual(profile.belt, 'مشکی')

		response = self.client.get(reverse('account_profile'))
		self.assertContains(response, 'جودو')
		self.assertContains(response, 'پیشرفته')
		self.assertContains(response, 'مشکی')

	def test_completion_percent_rises_after_filling_fields(self):
		user = self.make_user()
		self.client.force_login(user)
		before = self.client.get(reverse('account_profile')).context['completion_percent']

		self.client.post(reverse('account_profile'), {
			'first_name': 'نام تازه',
			'city': 'اصفهان',
			'discipline': 'جودو',
			'level': 'پیشرفته',
			'belt': 'مشکی',
		})

		after = self.client.get(reverse('account_profile')).context['completion_percent']
		self.assertLess(before, after)

	def test_posting_cannot_touch_a_second_account(self):
		owner = self.make_user()
		other = get_user_model().objects.create_user(
			phone='09120000031',
			first_name='دیگری',
			city='تبریز',
			is_profile_complete=True,
		)
		StudentProfile.objects.create(user=other, discipline='کشتی')
		self.client.force_login(owner)

		response = self.client.post(reverse('account_profile'), {
			'first_name': 'نام تازه',
			'city': 'اصفهان',
			'discipline': 'جودو',
			'user': other.pk,
			'id': other.pk,
			'pk': other.pk,
			'phone': other.phone,
		})

		self.assertRedirects(response, reverse('account'))
		other = get_user_model().objects.get(pk=other.pk)
		self.assertEqual(other.first_name, 'دیگری')
		self.assertEqual(other.city, 'تبریز')
		self.assertEqual(other.student_profile.discipline, 'کشتی')
		owner = get_user_model().objects.get(pk=owner.pk)
		self.assertEqual(owner.first_name, 'نام تازه')
		self.assertEqual(owner.city, 'اصفهان')
		self.assertEqual(owner.phone, self.phone)


class ProfileRoleBranchTests(TestCase):
	def render_for(self, phone, role):
		user = get_user_model().objects.create_user(
			phone=phone,
			role=role,
			is_profile_complete=True,
		)
		self.client.force_login(user)
		return self.client.get(reverse('account_profile'))

	def test_coach_role_gets_status_and_its_own_section(self):
		response = self.render_for('09120000050', get_user_model().Role.COACH)

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'accounts/profile.html')
		self.assertIsNone(response.context['student_form'])
		# `coaches` registers its own section from `CoachesConfig.ready()`,
		# so a coach sees the common rows plus the coach one — never a
		# student section, and never a crash when the portfolio is missing.
		self.assertEqual(
			[label for label, _, _ in response.context['completion_rows']],
			['اطلاعات پایه', 'اطلاعات مربی'],
		)
		self.assertEqual(response.context['completion_percent'], 0)
		self.assertContains(response, 'حساب مربی')
		self.assertContains(response, 'ویرایش پورتفولیو')

	def test_gym_role_gets_status_and_a_link_to_its_panel(self):
		response = self.render_for('09120000051', get_user_model().Role.GYM)

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'accounts/profile.html')
		self.assertIsNone(response.context['student_form'])
		# `gyms` registers its own section from `GymsConfig.ready()`.
		self.assertEqual(
			[label for label, _, _ in response.context['completion_rows']],
			['اطلاعات پایه', 'اطلاعات باشگاه'],
		)
		self.assertContains(response, 'حساب باشگاه')
		self.assertContains(response, 'پنل باشگاه')

	def test_unknown_role_falls_back_to_the_common_section(self):
		user = get_user_model().objects.create_user(
			phone='09120000052',
			role='visitor',
			is_profile_complete=True,
		)

		rows = breakdown(user)

		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0][0], 'اطلاعات پایه')
		self.assertEqual(percent(user), 0)


@override_settings(SMS_BACKEND='accounts.sms.FakeSMSBackend')
class PhoneVerifiedTests(TestCase):
	phone = '09120000040'
	password = 'Safe-Training-Password-914!'

	def setUp(self):
		cache.clear()
		FakeSMSBackend.messages.clear()

	def verify_by_sms(self, role='student'):
		"""Drive the real OTP flow: request a code, then submit the sent one."""
		self.client.post(reverse('phone_auth:sms_login'), {'phone': self.phone, 'role': role})
		_, code = FakeSMSBackend.messages[-1]
		return self.client.post(reverse('phone_auth:verify_otp'), {'code': code})

	def test_otp_verification_signs_the_user_in(self):
		self.verify_by_sms()

		user = get_user_model().objects.get(phone=self.phone)
		self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

	def test_password_login_still_works_for_legacy_accounts(self):
		get_user_model().objects.create_user(
			phone=self.phone,
			password=self.password,
			is_profile_complete=True,
		)

		response = self.client.post(reverse('phone_auth:login'), {
			'phone': self.phone,
			'password': self.password,
		})

		self.assertRedirects(response, reverse('account'))

	def test_existing_admin_created_account_is_picked_up_by_otp(self):
		# An account made through the staff route already holds this phone and
		# the coach role; OTP must adopt it instead of duplicating it.
		staff = get_user_model().objects.create_superuser(
			phone='09120000199',
			password=self.password,
		)
		self.client.force_login(staff)
		response = self.client.post(reverse('admin:accounts_user_add'), {
			'username': 'admin-made-coach',
			'password1': self.password,
			'password2': self.password,
			'phone': self.phone,
			'role': get_user_model().Role.COACH,
			'city': 'کرج',
			'is_profile_complete': 'on',
		})
		self.assertEqual(response.status_code, 302)
		self.assertTrue(get_user_model().objects.filter(phone=self.phone).exists())
		self.client.logout()

		self.verify_by_sms(role='student')

		user = get_user_model().objects.get(phone=self.phone)
		self.assertEqual(user.role, get_user_model().Role.COACH)
		self.assertEqual(get_user_model().objects.filter(phone=self.phone).count(), 1)


class UserAdminProfileFieldsTests(TestCase):
	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000190',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(self.staff)

	def test_changelist_renders(self):
		get_user_model().objects.create_user(phone='09120000191')

		response = self.client.get(reverse('admin:accounts_user_changelist'))

		self.assertEqual(response.status_code, 200)

	def test_change_form_renders_image(self):
		user = get_user_model().objects.create_user(phone='09120000192')

		response = self.client.get(reverse('admin:accounts_user_change', args=[user.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'name="image"')


class ProfileFactsRegistryTests(TestCase):
	"""The role rows on the profile page (spec P-B03), registry side.

	`accounts` may not import `coaches` or `gyms`, so this module never
	builds their objects: an unregistered role must simply come back empty
	and leave the page rendering.
	"""

	def test_a_student_with_no_links_has_no_facts(self):
		user = get_user_model().objects.create_user(phone='09120000200')

		self.assertEqual(facts(user), [])

	def test_an_unknown_role_never_crashes_the_registry(self):
		user = get_user_model().objects.create_user(
			phone='09120000201',
			role='not-a-role-yet',
		)

		self.assertEqual(facts(user), [])

	def test_the_profile_page_carries_the_facts_context(self):
		user = get_user_model().objects.create_user(phone='09120000202')
		self.client.force_login(user)

		response = self.client.get(reverse('account_profile'))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'accounts/profile.html')
		self.assertIn('profile_facts', response.context)
		self.assertEqual(response.context['profile_facts'], [])


@override_settings(
	SMS_BACKEND='accounts.sms.MeliPayamakSMSBackend',
	MELIPAYAMAK_OTP_URL='https://console.melipayamak.com/api/send/otp/test-console-key',
	MELIPAYAMAK_ADVANCED_URL='https://console.melipayamak.com/api/send/advanced/test-console-key',
	MELIPAYAMAK_SENDER='50004001166638',
)
class MeliPayamakBackendTests(TestCase):
	"""The console contract, pinned to what the live API really answers.

	The response shapes below are not invented: the gateway returns HTTP 200
	for a refused send and 400 for an unknown key, so a status-code check
	would pass while nothing is delivered. Only a `code` or a non-empty
	`recIds` in the body means a message went out.
	"""

	phone = '09123456789'

	def setUp(self):
		cache.clear()

	def mock_post(self, status_code=200, payload=None, side_effect=None):
		patcher = mock.patch('accounts.sms.requests.post')
		self.addCleanup(patcher.stop)
		post = patcher.start()
		if side_effect is not None:
			post.side_effect = side_effect
		else:
			response = mock.Mock()
			response.status_code = status_code
			response.json.return_value = payload
			post.return_value = response
		return post

	def test_the_gateway_generated_code_is_what_comes_back(self):
		self.mock_post(payload={'code': '711270', 'status': 'عملیات موفق'})

		code = MeliPayamakSMSBackend().send_otp(self.phone, '00000')

		self.assertEqual(code, '711270')

	def test_the_request_targets_the_configured_otp_address(self):
		post = self.mock_post(payload={'code': '711270', 'status': 'عملیات موفق'})

		MeliPayamakSMSBackend().send_otp(self.phone, '00000')

		post.assert_called_once_with(
			settings.MELIPAYAMAK_OTP_URL,
			json={'to': self.phone},
			timeout=MeliPayamakSMSBackend.timeout,
		)

	def test_an_otp_answer_without_a_code_is_a_failure(self):
		self.mock_post(payload={'status': 'مستلزم تنظیم و تأیید مدیر'})

		with self.assertRaisesMessage(MeliPayamakError, 'مستلزم تنظیم و تأیید مدیر'):
			MeliPayamakSMSBackend().send_otp(self.phone, '00000')

	def test_a_rejected_request_carries_the_gateway_message(self):
		self.mock_post(status_code=400, payload={'status': 'کلید کنسول معتبر نیست'})

		with self.assertRaisesMessage(MeliPayamakError, 'کلید کنسول معتبر نیست'):
			MeliPayamakSMSBackend().send_otp(self.phone, '00000')

	def test_send_text_posts_a_recipient_list_and_the_sender_line(self):
		post = self.mock_post(payload={'recIds': [4613589777348715441], 'status': 'عملیات موفق'})

		MeliPayamakSMSBackend().send_text(self.phone, 'سلام')

		post.assert_called_once_with(
			settings.MELIPAYAMAK_ADVANCED_URL,
			json={'from': '50004001166638', 'to': [self.phone], 'text': 'سلام'},
			timeout=MeliPayamakSMSBackend.timeout,
		)

	def test_send_text_fails_when_no_receipt_comes_back(self):
		# HTTP 200 and still nothing sent: this is exactly how `send/simple`
		# answers a payload that validated perfectly.
		self.mock_post(payload={'status': 'ارسال نشده'})

		with self.assertRaisesMessage(MeliPayamakError, 'ارسال نشده'):
			MeliPayamakSMSBackend().send_text(self.phone, 'سلام')

	def test_send_text_returns_the_receipt_ids(self):
		# A receipt is the only handle on a message once it has left, and
		# without one there is nothing to hand to `delivery_status`.
		self.mock_post(payload={'recIds': [4613589777348715441], 'status': 'عملیات موفق'})

		rec_ids = MeliPayamakSMSBackend().send_text(self.phone, 'سلام')

		self.assertEqual(rec_ids, [4613589777348715441])

	def test_send_shared_posts_a_template_body_to_the_shared_address(self):
		# `send/shared` differs from `send/advanced` in both the shape of the
		# address and the payload: `to` is a plain string and the text is a
		# body id, because the wording is approved in the console ahead of
		# time — which is what lets it past number-level filtering.
		post = self.mock_post(payload={'recIds': [4915136563476801167], 'status': 'عملیات موفق'})

		rec_ids = MeliPayamakSMSBackend().send_shared(self.phone, 613279, 'سلام')

		post.assert_called_once_with(
			'https://console.melipayamak.com/api/send/shared/test-console-key',
			json={'bodyId': 613279, 'to': self.phone, 'args': ['سلام']},
			timeout=MeliPayamakSMSBackend.timeout,
		)
		self.assertEqual(rec_ids, [4915136563476801167])

	def test_send_shared_without_an_argument_sends_an_empty_list(self):
		post = self.mock_post(payload={'recIds': [1], 'status': 'عملیات موفق'})

		MeliPayamakSMSBackend().send_shared(self.phone, 613279)

		self.assertEqual(post.call_args.kwargs['json']['args'], [])

	def test_send_shared_fails_when_no_receipt_comes_back(self):
		self.mock_post(payload={'status': 'ارسال نشده'})

		with self.assertRaisesMessage(MeliPayamakError, 'ارسال نشده'):
			MeliPayamakSMSBackend().send_shared(self.phone, 613279)

	def test_send_shared_defaults_to_the_configured_body(self):
		# No caller carries an id: MELIPAYAMAK_BODY_ID is the one place it
		# is decided, so rotating the template means editing .env only.
		post = self.mock_post(payload={'recIds': [1], 'status': 'عملیات موفق'})

		with override_settings(MELIPAYAMAK_BODY_ID=613279):
			MeliPayamakSMSBackend().send_shared(self.phone, arg='سلام')

		self.assertEqual(post.call_args.kwargs['json']['bodyId'], 613279)

	def test_send_shared_without_a_body_is_a_configuration_error(self):
		# 0 means "not configured" and must never reach the gateway as
		# bodyId 0, which would be an arbitrary template.
		with override_settings(MELIPAYAMAK_BODY_ID=0):
			with self.assertRaises(ImproperlyConfigured):
				MeliPayamakSMSBackend().send_shared(self.phone, arg='سلام')

	def test_delivery_status_posts_the_receipts_to_the_receive_address(self):
		# The `receive/<method>` address is derived from the configured send
		# address so the console key is never spelled out a second time.
		post = self.mock_post(payload={'results': [''], 'resultsAsCode': [255]})

		MeliPayamakSMSBackend().delivery_status([4915136563476801167])

		post.assert_called_once_with(
			'https://console.melipayamak.com/api/receive/status/test-console-key',
			json={'recIds': [4915136563476801167]},
			timeout=MeliPayamakSMSBackend.timeout,
		)

	def test_delivery_status_reports_what_the_send_side_concealed(self):
		# `send/advanced` answers عملیات موفق for a message it has only
		# queued; the refusal only appears here, which is the whole reason
		# this method exists.
		self.mock_post(payload={'results': ['ارسال نشده'], 'resultsAsCode': [-1]})

		rows = MeliPayamakSMSBackend().delivery_status([4803588030106239568])

		self.assertEqual(rows, [
			{'rec_id': 4803588030106239568, 'code': -1, 'status': 'ارسال نشده'},
		])

	def test_delivery_status_keeps_receipts_lined_up_when_the_report_is_short(self):
		# The carrier reports back per message and not always at once, so a
		# short report must not shift the remaining receipts onto the wrong id.
		self.mock_post(payload={'results': [''], 'resultsAsCode': [0]})

		rows = MeliPayamakSMSBackend().delivery_status([111, 222])

		self.assertEqual([row['rec_id'] for row in rows], [111, 222])
		self.assertEqual(rows[0]['code'], 0)
		self.assertIsNone(rows[1]['code'])
		self.assertEqual(rows[1]['status'], '')

	def test_delivery_status_without_an_address_is_a_configuration_error(self):
		with override_settings(MELIPAYAMAK_ADVANCED_URL=''):
			with self.assertRaises(ImproperlyConfigured):
				MeliPayamakSMSBackend().delivery_status([1])

	def test_the_console_key_never_reaches_an_error_message(self):
		self.mock_post(side_effect=requests.ConnectionError(
			'connection refused: /api/send/otp/test-console-key'
		))

		with self.assertRaises(MeliPayamakError) as caught:
			MeliPayamakSMSBackend().send_otp(self.phone, '00000')

		self.assertNotIn('test-console-key', str(caught.exception))
		# `from None`: chaining would print the original message — key and
		# all — into whatever log catches this.
		self.assertIsNone(caught.exception.__cause__)

	def test_a_missing_address_is_a_configuration_error(self):
		with override_settings(MELIPAYAMAK_OTP_URL=''):
			with self.assertRaises(ImproperlyConfigured):
				MeliPayamakSMSBackend().send_otp(self.phone, '00000')

	def test_the_stored_hash_is_for_the_code_the_gateway_sent(self):
		self.mock_post(payload={'code': '711270', 'status': 'عملیات موفق'})

		otp = send_otp(self.phone)

		self.assertTrue(otp.verify('711270'))
		self.assertFalse(otp.verify('00000'))

	def test_a_six_digit_gateway_code_logs_the_user_in(self):
		"""The width is set in the MeliPayamak panel, so the form pins none."""
		self.mock_post(payload={'code': '711270', 'status': 'عملیات موفق'})
		self.client.post(reverse('phone_auth:sms_login'), {
			'phone': self.phone,
			'role': 'student',
			'next_url': '',
		})

		response = self.client.post(reverse('phone_auth:verify_otp'), {'code': '711270'})

		self.assertEqual(response.status_code, 302)
		self.assertEqual(response.url, reverse('phone_auth:complete_profile'))
		self.assertTrue(get_user_model().objects.filter(phone=self.phone).exists())

	def test_a_code_outside_the_supported_range_is_a_field_error(self):
		self.mock_post(payload={'code': '711270', 'status': 'عملیات موفق'})
		self.client.post(reverse('phone_auth:sms_login'), {
			'phone': self.phone,
			'role': 'student',
			'next_url': '',
		})

		response = self.client.post(reverse('phone_auth:verify_otp'), {'code': '123'})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'کد باید بین چهار تا هشت رقم باشد.')

	def test_a_failed_send_writes_no_otp_behind(self):
		self.mock_post(payload={'status': 'ارسال نشده'})

		with self.assertRaises(MeliPayamakError):
			send_otp(self.phone)

		self.assertFalse(OTPCode.objects.filter(phone=self.phone).exists())

	def test_a_gateway_failure_is_a_form_error_not_a_500(self):
		self.mock_post(payload={'status': 'ارسال نشده'})

		response = self.client.post(reverse('phone_auth:sms_login'), {
			'phone': self.phone,
			'role': 'student',
			'next_url': '',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'ارسال پیامک با خطا مواجه شد.')
		self.assertFalse(OTPCode.objects.filter(phone=self.phone).exists())

