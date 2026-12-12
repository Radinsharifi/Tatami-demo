import logging
from functools import partial

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import Signal, receiver
from django.utils.module_loading import import_string

from .models import SignupLead, User
from .phone import normalize_iranian_phone

logger = logging.getLogger(__name__)

# Sent once, right after a user finishes the profile form. Kept as a signal so
# other apps (gems) can react without `accounts` depending on them.
profile_completed = Signal()


@receiver(post_save, sender=User)
def create_coach_signup_lead(sender, instance, created, **kwargs):
	if created and instance.role == User.Role.COACH:
		SignupLead.objects.get_or_create(user=instance)


@receiver(profile_completed, sender=User)
def notify_coach_signup(sender, user, **kwargs):
	if user.role != User.Role.COACH or not settings.COACH_SIGNUP_SMS_PHONES:
		return

	message = f'کاربر ( مربی) در وبسایت با شماره {user.phone} ثبت نام کرد'
	transaction.on_commit(partial(send_coach_signup_sms, user.pk, message), using=user._state.db)


def send_coach_signup_sms(user_id, message):
	backend_path = settings.COACH_SIGNUP_SMS_BACKEND or settings.SMS_BACKEND
	if not backend_path:
		logger.warning('No SMS backend is configured for coach signup notification (user %s).', user_id)
		return

	try:
		backend = import_string(backend_path)()
	except Exception:
		logger.exception('Could not load SMS backend for coach signup (user %s).', user_id)
		return

	recipients = set()
	for configured_phone in settings.COACH_SIGNUP_SMS_PHONES:
		try:
			phone = normalize_iranian_phone(configured_phone)
			if phone not in recipients:
				recipients.add(phone)
				backend.send_text(phone, message)
		except Exception:
			logger.exception('Could not send coach signup notification (user %s).', user_id)
