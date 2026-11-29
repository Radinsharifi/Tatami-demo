import logging

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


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
