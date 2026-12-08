import logging

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class SMSDeliveryError(Exception):
	"""The configured gateway refused the message or could not be reached."""


class MeliPayamakError(SMSDeliveryError):
	"""MeliPayamak answered, but not in a way that delivers a message."""


class ConsoleSMSBackend:
	def send_otp(self, phone, code):
		if not settings.DEBUG:
			raise ImproperlyConfigured('Console SMS delivery is only available in DEBUG mode.')
		logger.warning('DEV OTP for %s: %s', phone[-4:].rjust(len(phone), '*'), code)

	def send_text(self, phone, message):
		"""A free-form message (e.g. a new service request for a provider).

		Kept next to `send_otp` on the same backend so switching `SMS_BACKEND`
		to a real gateway upgrades both flows at once. Outside DEBUG it
		refuses exactly like `send_otp`: a console can never be the live
		delivery channel.
		"""
		if not settings.DEBUG:
			raise ImproperlyConfigured('Console SMS delivery is only available in DEBUG mode.')
		logger.warning('DEV SMS to %s: %s', phone[-4:].rjust(len(phone), '*'), message)


class FakeSMSBackend:
	messages = []
	texts = []

	def send_otp(self, phone, code):
		self.messages.append((phone, code))

	def send_text(self, phone, message):
		self.texts.append((phone, message))


def _describe(data):
	"""Turn a MeliPayamak error body into a message safe to show and log.

	The console answers with three different shapes: `{"status": ...}` for
	its own refusals, ASP.NET's `title` + `errors` for a malformed payload,
	and plain success bodies that carry no error at all.
	"""
	if not isinstance(data, dict):
		return 'MeliPayamak rejected the request.'
	if data.get('status'):
		return str(data['status'])
	errors = data.get('errors')
	if isinstance(errors, dict):
		parts = [
			f'{key}: {", ".join(str(item) for item in values)}'
			for key, values in errors.items()
			if isinstance(values, list)
		]
		if parts:
			return f'{data.get("title", "Invalid request")} ({"; ".join(parts)})'
	if data.get('title'):
		return str(data['title'])
	return 'MeliPayamak rejected the request.'


def _redact(text):
	"""Strip the console key out before a message reaches a log.

	`requests`/urllib3 quote only the path — `url: /api/send/otp/<key>` —
	not the full address, and views log chained exceptions, so the key
	itself has to be removed rather than the URL it sits in.
	"""
	for url in (settings.MELIPAYAMAK_OTP_URL, settings.MELIPAYAMAK_ADVANCED_URL):
		if not url:
			continue
		text = text.replace(url, 'https://console.melipayamak.com/api/send/...')
		key = url.rstrip('/').rsplit('/', 1)[-1]
		if key:
			text = text.replace(key, '<console-key>')
	return text


class MeliPayamakSMSBackend:
	"""Console REST API (console.melipayamak.com).

	Each method has its own address whose last path segment is the console
	key; both addresses and the sender line come from the environment.

	`send_otp` posts to `send/otp`, where MeliPayamak generates the code,
	texts it, and returns it in `code`. That returned value is what gets
	hashed into `OTPCode`, so the caller must prefer it over the code it
	passed in — passing one here is only a fallback for a gateway that
	generates nothing of its own.

	`send_text` posts to `send/advanced`, whose `to` must be a JSON array.
	`send/simple` is deliberately not used: it answers HTTP 200 with
	`{"status":"ارسال نشده"}` for a payload that validates perfectly, so a
	success here means a non-empty `recIds` and nothing else.

	The HTTP status never means delivery. MeliPayamak returns 200 for a
	refused send and 400 for an unknown key, so both are judged on the body.
	"""

	timeout = 15

	def send_otp(self, phone, code):
		data = self._post(settings.MELIPAYAMAK_OTP_URL, {'to': phone})
		delivered = data.get('code')
		if not delivered:
			raise MeliPayamakError(_describe(data))
		return str(delivered)

	def send_text(self, phone, message):
		data = self._post(settings.MELIPAYAMAK_ADVANCED_URL, {
			'from': settings.MELIPAYAMAK_SENDER,
			'to': [phone],
			'text': message,
		})
		if not data.get('recIds'):
			raise MeliPayamakError(_describe(data))

	def _post(self, url, payload):
		if not url:
			raise ImproperlyConfigured(
				'MeliPayamak is not configured: set MELIPAYAMAK_OTP_URL and '
				'MELIPAYAMAK_ADVANCED_URL in the environment.'
			)
		try:
			response = requests.post(url, json=payload, timeout=self.timeout)
		except requests.RequestException as exc:
			# `from None` keeps the original message — which carries the URL
			# and therefore the key — out of the chained traceback.
			raise MeliPayamakError(_redact(f'{type(exc).__name__}: {exc}')) from None
		try:
			data = response.json()
		except ValueError:
			raise MeliPayamakError(
				f'MeliPayamak answered with HTTP {response.status_code} and a non-JSON body.'
			)
		if not isinstance(data, dict):
			raise MeliPayamakError('MeliPayamak answered with an unexpected payload.')
		if response.status_code >= 400:
			raise MeliPayamakError(_describe(data))
		return data
