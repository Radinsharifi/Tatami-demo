from django import forms

from accounts.phone import normalize_iranian_phone

from .models import ServiceRequest


class ContactRequestForm(forms.ModelForm):
	"""The «درخواست ارتباط/رزرو» form on a provider's detail page.

	`provider`, `requester`, `status` and `notified` are deliberately not
	form fields: the view stamps them from the URL and the signed-in
	account, so a visitor can never aim someone else's request at another
	provider or set their own status. The phone and the note are the
	user's to write; the idempotency key is minted by the page. All three
	are validated here.
	"""

	class Meta:
		model = ServiceRequest
		fields = ('phone', 'message')
		labels = {
			'phone': 'شمارهٔ تماس شما',
			'message': 'پیام یا توضیح درخواست',
		}
		widgets = {
			'message': forms.Textarea(attrs={
				'rows': 3,
				'placeholder': 'مثلاً: وقت ویزیت پنجشنبهٔ صبح را می‌خواهم. (اختیاری)',
			}),
		}

	# Declared wider than the 11-character column on purpose: the model
	# column stores the canonical `09xxxxxxxxx`, but the box must accept
	# whatever people paste — `+98…`, spaces, Persian digits — and
	# `normalize_iranian_phone` folds it down in `clean_phone`.
	phone = forms.CharField(
		label='شمارهٔ تماس شما',
		max_length=20,
		widget=forms.TextInput(attrs={'placeholder': '۰۹۱۲۳۴۵۶۷۸۹'}),
	)

	# The detail page mints one UUID per GET and the view looks the row
	# up with it: a double click or a re-sent form carries the same key,
	# so it can never create a second request (or a second SMS).
	# Required — a client without a usable key fails validation before
	# any row is written or any text is sent.
	idempotency_key = forms.UUIDField(
		label='کلید یکتای درخواست',
		widget=forms.HiddenInput,
	)

	def clean_phone(self):
		try:
			return normalize_iranian_phone(self.cleaned_data['phone'])
		except ValueError as exc:
			raise forms.ValidationError(str(exc)) from exc
