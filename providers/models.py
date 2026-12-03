from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django_jalali.db import models as jmodels

from accounts.phone import normalize_gym_phone


class ServiceCategory(models.Model):
	"""One row per service group («ارتوپد», «تغذیه», «فیزیوتراپی»…).

	The taxonomy is data, not code: the team adds, renames, reorders and
	deactivates categories in Django Admin, and the directory renders
	whatever active rows exist. Deleting a category never breaks a
	provider — the FK is `SET_NULL`, so the provider simply falls back to
	«بدون دسته‌بندی».
	"""

	objects = jmodels.jManager()

	name = models.CharField('نام دسته‌بندی', max_length=100)
	# Persian letters are allowed, so the directory filters with
	# `<str:slug>`-style query values rather than an ASCII-only converter.
	slug = models.SlugField('اسلاگ', max_length=100, unique=True, allow_unicode=True)
	is_active = models.BooleanField('نمایش در سایت', default=True)
	sort_order = models.PositiveSmallIntegerField('ترتیب نمایش', default=0)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)

	class Meta:
		verbose_name = 'دسته‌بندی خدمت'
		verbose_name_plural = 'دسته‌بندی‌های خدمت'
		ordering = ['sort_order', 'name']

	def clean(self):
		"""Keep the slug usable in a query string.

		`SlugField(allow_unicode=True)` happily stores spaces-free Persian
		text, but an admin typing «درمان دست» would otherwise produce an
		unusable value; normalize here so both the admin form and a shell
		`full_clean()` agree.
		"""
		super().clean()
		self.slug = (self.slug or '').strip()
		if not self.slug:
			raise ValidationError({'slug': 'اسلاگ نمی‌تواند خالی باشد.'})

	def __str__(self):
		return self.name


class Provider(models.Model):
	"""A doctor, specialist or specialized center shown in the directory.

	Public visibility is a single gate: `is_active` is the only flag the
	directory and detail views check, and only the team flips it in Django
	Admin. There is no self-service submission path in this phase.
	"""

	objects = jmodels.jManager()

	name = models.CharField('نام پزشک، متخصص یا مرکز', max_length=150)
	category = models.ForeignKey(
		ServiceCategory,
		verbose_name='دسته‌بندی خدمت',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='providers',
	)
	specialty = models.CharField('تخصص یا نوع خدمت', max_length=150)
	short_description = models.CharField('توضیح کوتاه', max_length=300, blank=True)
	description = models.TextField('توضیحات تکمیلی', blank=True)
	# Landlines (021…) and mobiles (09…) are both valid here, so this uses
	# the shared landline-or-mobile normalizer, the same rule as a club.
	phone = models.CharField('تلفن تماس', max_length=11)
	address = models.TextField('نشانی', blank=True)
	website = models.URLField('وب‌سایت', blank=True)
	# Public media (like `coaches.avatar`), not `PrivateUploadStorage`:
	# a logo is meant to be seen by every visitor.
	logo = models.ImageField('تصویر یا لوگو', upload_to='providers/logos/%Y/%m/', blank=True)
	is_active = models.BooleanField('نمایش در سایت', default=True)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)
	updated_at = jmodels.jDateTimeField('آخرین ویرایش', auto_now=True)

	class Meta:
		verbose_name = 'ارائه‌دهندهٔ خدمت'
		verbose_name_plural = 'ارائه‌دهندگان خدمات'
		ordering = ['-created_at']

	def clean(self):
		"""Normalize the contact number for the admin form too.

		Lives on the model (not a form) so Django Admin's generated form
		gets exactly the validation the site flow would — the rule the
		`gyms` app already follows.
		"""
		super().clean()
		if not self.phone:
			return
		try:
			self.phone = normalize_gym_phone(self.phone)
		except ValueError as exc:
			raise ValidationError({'phone': str(exc)}) from exc

	def __str__(self):
		return self.name


class ServiceRequest(models.Model):
	"""A user's «درخواست ارتباط/رزرو» sent to one provider.

	Created only by the signed-in request flow, never by hand. The row is
	the durable record: `notified` says whether the SMS actually left,
	so a missing gateway degrades into an admin-visible backlog instead of
	a failed user submission.
	"""

	objects = jmodels.jManager()

	class Status(models.TextChoices):
		NEW = 'new', 'جدید'
		CONTACTED = 'contacted', 'تماس گرفته شد'
		CLOSED = 'closed', 'بسته شده'

	provider = models.ForeignKey(
		Provider,
		verbose_name='ارائه‌دهنده',
		on_delete=models.CASCADE,
		related_name='requests',
	)
	# Nullable so deleting the requesting account never takes the
	# provider's backlog with it.
	requester = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		verbose_name='درخواست‌کننده',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='service_requests',
	)
	phone = models.CharField('شمارهٔ تماس', max_length=11)
	message = models.TextField('پیام', blank=True)
	status = models.CharField('وضعیت', max_length=20, choices=Status.choices, default=Status.NEW)
	notified = models.BooleanField('پیامک ارسال شده', default=False)
	# One UUID per rendered form: a duplicate click or a re-sent form
	# carries the same key, and the view's `get_or_create` collapses
	# them into one row (and one SMS). Nullable so rows written before
	# this guard existed stay untouched.
	idempotency_key = models.UUIDField('کلید یکتای درخواست', unique=True, null=True, blank=True)
	created_at = jmodels.jDateTimeField('زمان ثبت', auto_now_add=True)

	class Meta:
		verbose_name = 'درخواست خدمات'
		verbose_name_plural = 'درخواست‌های خدمات'
		ordering = ['-created_at']

	def clean(self):
		super().clean()
		if not self.phone:
			return
		try:
			self.phone = normalize_gym_phone(self.phone)
		except ValueError as exc:
			raise ValidationError({'phone': str(exc)}) from exc

	def __str__(self):
		return f'{self.provider} — {self.phone}'
