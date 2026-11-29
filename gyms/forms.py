import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.forms import BaseInlineFormSet

from accounts.phone import normalize_gym_phone

from .models import Gym, GymCoachPlaceholder

# Coordinates are English digits end to end (Neshan's format); the parser
# only has to see through the separators people paste around them — comma,
# space, semicolon, parentheses. No quantizing here: precision is the model
# column's job (and SQLite/PostgreSQL round it on their own terms).
_LOCATION_NUMBER = re.compile(r'[-+]?\d+(?:\.\d+)?')


def parse_location(text):
	"""One pasted «lat, lng» pair → validated `(lat, lng)` Decimals."""
	numbers = _LOCATION_NUMBER.findall(text or '')
	if len(numbers) != 2:
		raise forms.ValidationError(
			'عرض و طول جغرافیایی را با ویرگول از هم جدا کنید، '
			'مثلاً 35.68454828336553,51.36343921954622'
		)
	try:
		lat = Decimal(numbers[0])
		lng = Decimal(numbers[1])
	except InvalidOperation as exc:
		raise forms.ValidationError('مختصات جغرافیایی نامعتبر است.') from exc
	if not -90 <= lat <= 90:
		raise forms.ValidationError('عرض جغرافیایی باید بین ۹۰- تا ۹۰+ باشد.')
	if not -180 <= lng <= 180:
		raise forms.ValidationError('طول جغرافیایی باید بین ۱۸۰- تا ۱۸۰+ باشد.')
	return lat, lng


class GymForm(forms.ModelForm):
	"""The shared club-creation form: used by the owner flow and the admin.

	One paste-box `location` replaces the old latitude/longitude pair: no
	one types coordinates by hand, everyone copies «lat,lng» from a map.
	Geolocation is optional, so an empty box never blocks creation.
	Subordinates (coaches/students) are deliberately absent for the same
	reason: empty lists must never block creation.
	"""

	location = forms.CharField(
		label='موقعیت جغرافیایی',
		required=False,
		help_text='عرض و طول را از نقشه کپی کنید و جای‌گذاری کنید، مثلاً '
			'35.68454828336553,51.36343921954622 — اختیاری است.',
		widget=forms.TextInput(attrs={
			'placeholder': '35.68454828336553,51.36343921954622',
			'dir': 'ltr',
		}),
	)

	class Meta:
		model = Gym
		fields = ('name', 'phone', 'address', 'location')
		widgets = {
			'name': forms.TextInput(attrs={'placeholder': 'مثلاً باشگاه آزادی'}),
			'address': forms.Textarea(attrs={'rows': 3, 'placeholder': 'نشانی کامل باشگاه'}),
		}

	def clean_location(self):
		"""Split the paste-box onto the two model columns.

		`latitude`/`longitude` are not form fields, so ModelForm skips them
		during `_post_clean`; assigning them on `self.instance` here is what
		puts them on the row.
		"""
		raw = (self.cleaned_data.get('location') or '').strip()
		if not raw:
			self.instance.latitude = None
			self.instance.longitude = None
			return ''
		lat, lng = parse_location(raw)
		self.instance.latitude = lat
		self.instance.longitude = lng
		return raw

	# Phone normalization/validation is `Gym.clean()`'s job so the admin's
	# generated form behaves identically; a field-level `clean_phone` here
	# would only duplicate the error message.


class GymAdminForm(GymForm):
	"""Admin variant: the same single location box plus the fields only the
	team sets (status, owner)."""

	class Meta(GymForm.Meta):
		fields = ('name', 'phone', 'address', 'location', 'status', 'owner')


class GymCoachPlaceholderForm(forms.ModelForm):
	"""Add a coach who has no Tatami Plus account yet (text roster entry)."""

	class Meta:
		model = GymCoachPlaceholder
		fields = ('name', 'phone')
		widgets = {
			'name': forms.TextInput(attrs={'placeholder': 'نام مربی'}),
			'phone': forms.TextInput(attrs={'placeholder': '۰۹۱۲… (اختیاری)'}),
		}

	def clean_phone(self):
		phone = (self.cleaned_data.get('phone') or '').strip()
		if not phone:
			return ''
		try:
			return normalize_gym_phone(phone)
		except ValueError as exc:
			raise forms.ValidationError(str(exc)) from exc


class LinkCoachForm(forms.Form):
	"""Link an existing coach account by phone number.

	The phone lookup keeps `gyms` free of any `coaches` import (the reverse
	`portfolio` relation is read at runtime, exactly like `accounts` does),
	so the dependency stays one-way: coaches → gyms.
	"""

	phone = forms.CharField(
		label='شمارهٔ همراه مربی',
		max_length=20,
		widget=forms.TextInput(attrs={'placeholder': '۰۹۱۲۳۴۵۶۷۸۹'}),
		help_text='مربی باید قبلاً در تاتامی پلاس ثبت‌نام کرده باشد؛ در غیر این صورت او را به‌صورت متنی اضافه کنید.',
	)

	def clean_phone(self):
		try:
			return normalize_gym_phone(self.cleaned_data['phone'])
		except ValueError as exc:
			raise forms.ValidationError(str(exc)) from exc


class GymWorkingHourFormSet(BaseInlineFormSet):
	"""Reject duplicate days: on add, rows are saved before the unique
	constraint can be checked against the not-yet-saved club.

	The admin inline wires this class through `inlineformset_factory`
	internally (`GymWorkingHourInline.formset`), so no factory lives here.
	"""

	def clean(self):
		super().clean()
		if any(self.errors):
			return
		seen = set()
		for form in self.forms:
			if not form.cleaned_data or form.cleaned_data.get('DELETE'):
				continue
			day = form.cleaned_data.get('day')
			if day is None:
				continue
			if day in seen:
				raise forms.ValidationError('هر روز هفته فقط یک بار می‌تواند ثبت شود.')
			seen.add(day)
