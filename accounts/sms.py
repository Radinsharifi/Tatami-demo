import logging
from urllib.parse import urlsplit, urlunsplit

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


def _console_url(send_url, section, method):
	"""Build `<section>/<method>` from a configured `send/<…>` address.

	Every console endpoint shares one key, so the key is lifted out of
	whichever send address is already configured rather than adding more
	settings that could drift out of step with the others. The host is
	taken from that address too, so a proxy or a renamed console keeps
	working without a second edit.
	"""
	if not send_url:
		return None
	parts = urlsplit(send_url)
	key = parts.path.rstrip('/').rsplit('/', 1)[-1]
	if not key:
		return None
	return urlunsplit((parts.scheme, parts.netloc, f'/api/{section}/{method}/{key}', '', ''))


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
	success here means a non-empty `recIds` and nothing else — which is why
	`send_text` returns those receipt ids: a receipt is the only handle on
	a message once it has left, and without it there is no way to ask
	`delivery_status` whether it ever arrived.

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
		rec_ids = data.get('recIds')
		if not rec_ids:
			raise MeliPayamakError(_describe(data))
		return list(rec_ids)

	def send_shared(self, phone, body_id=None, arg=''):
		"""Send a pre-approved body template through `send/shared`.

		`to` is a plain string here rather than a list, and the text lives
		in the console as `bodyId` with `arg` filling its one placeholder.
		The template is approved ahead of time, which is the reason this
		route reaches numbers the free-text routes get filtered on.

		`body_id` defaults to `MELIPAYAMAK_BODY_ID` so every caller shares
		one configured template instead of carrying its own id; passing one
		explicitly is only for probing a different body.
		"""
		body_id = body_id or settings.MELIPAYAMAK_BODY_ID
		if not body_id:
			raise ImproperlyConfigured(
				'MeliPayamak body template is not configured: set MELIPAYAMAK_BODY_ID '
				'in the environment.'
			)
		data = self._post(
			_console_url(settings.MELIPAYAMAK_ADVANCED_URL, 'send', 'shared'),
			{'bodyId': body_id, 'to': phone, 'args': [arg] if arg else []},
		)
		rec_ids = data.get('recIds')
		if not rec_ids:
			raise MeliPayamakError(_describe(data))
		return list(rec_ids)

	def delivery_status(self, rec_ids):
		"""What the console says became of messages it already accepted.

		A receipt from `send/advanced` only proves the gateway *queued* the
		message, so this is the one call that can confirm delivery: a spend
		that fails after acceptance — an exhausted balance, a refused sender
		line — arrives here as `ارسال نشده` with code -1 while the send
		still answered `عملیات موفق`. Code 0 means the carrier delivered it
		and 255 means no report has come back yet.

		Returns one `{'rec_id', 'code', 'status'}` per id asked for, in the
		order asked, so a caller can line receipts up against its own list.
		"""
		rec_ids = [int(rec_id) for rec_id in rec_ids]
		url = _console_url(settings.MELIPAYAMAK_ADVANCED_URL, 'receive', 'status')
		if not url:
			raise ImproperlyConfigured(
				'MeliPayamak is not configured: set MELIPAYAMAK_ADVANCED_URL in the environment.'
			)
		data = self._post(url, {'recIds': rec_ids})
		results = data.get('results') or []
		codes = data.get('resultsAsCode') or []
		return [
			{
				'rec_id': rec_id,
				'code': codes[index] if index < len(codes) else None,
				'status': results[index] if index < len(results) else '',
			}
			for index, rec_id in enumerate(rec_ids)
		]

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
