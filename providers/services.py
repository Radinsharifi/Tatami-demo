import logging

from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)


def send_request_notification(service_request):
	"""Text the provider that a user asked to be contacted.

	Returns `True` only when the configured backend actually accepted the
	message. Every unconfigured or broken path — no `SMS_BACKEND`, an old
	backend without `send_text`, a gateway timeout — returns `False` and
	leaves a log line instead of raising: the request row is already saved
	and must never be lost because a gateway is missing (the deployment
	still has no real SMS key, so this is the documented dependency).

	The caller stores the result in `ServiceRequest.notified`, which is
	what the team watches in Django Admin until a real gateway exists.
	"""
	backend_path = settings.SMS_BACKEND
	if not backend_path:
		logger.warning(
			'SMS_BACKEND is not configured; service request %s is stored but not sent.',
			service_request.pk,
		)
		return False

	try:
		backend = import_string(backend_path)()
		send_text = getattr(backend, 'send_text', None)
		if send_text is None:
			logger.warning(
				'SMS backend %s has no send_text(); service request %s is stored but not sent.',
				backend_path,
				service_request.pk,
			)
			return False
		send_text(service_request.provider.phone, build_message(service_request))
	except Exception:
		logger.exception(
			'SMS delivery failed for service request %s; it stays stored with notified=False.',
			service_request.pk,
		)
		return False
	return True


def build_message(service_request):
	"""The Persian text the provider receives."""
	phone = service_request.phone
	message = f'تاتامی پلاس: درخواست ارتباط از {phone}.'
	if service_request.message:
		message += f' پیام: {service_request.message[:120]}'
	return message
