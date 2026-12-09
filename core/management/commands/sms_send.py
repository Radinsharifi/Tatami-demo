"""Send a real SMS from the terminal, then ask the console what became of it.

The site only sends as a side effect of logging in or filing a contact
request, which makes "is the gateway actually delivering?" an awkward
question to answer by hand. This drives the very same `SMS_BACKEND` the
views use, so it tests the configuration that will really ship:

    manage.py sms_send --to 09915401811 --text "سلام"
    manage.py sms_send --to 09915401811 --otp
    manage.py sms_send --request 12
    manage.py sms_send --check 4915136563476801167

Every send prints its receipt id, and `--check` reports delivery for it.
The second step is not optional in practice: the send side answers
`عملیات موفق` for a message it has only queued, so a receipt on its own
never means a phone buzzed — an exhausted balance or a refused sender
line surfaces only in the delivery report.
"""

import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils.module_loading import import_string

from accounts.phone import normalize_iranian_phone
from accounts.sms import SMSDeliveryError
from providers.models import ServiceRequest
from providers.services import build_message

# Persian by default so the default path exercises the same UCS-2 encoding
# the real notifications go out with.
DEFAULT_TEXT = 'تاتامی پلاس: این یک پیامک آزمایشی است.'

# `resultsAsCode` from the console's own delivery report.
DELIVERY_CODES = {
	0: 'تحویل داده شد',
	-1: 'ارسال نشد',
	255: 'گزارشی هنوز نرسیده است',
}


class Command(BaseCommand):
	help = 'Send a test SMS through the configured SMS_BACKEND and report delivery by receipt id.'

	def add_arguments(self, parser):
		parser.add_argument('--to', help='Recipient as 09xxxxxxxxx; +98 and Persian digits are accepted.')
		parser.add_argument('--text', nargs='?', const=DEFAULT_TEXT,
			help='Free-form text sent through send/advanced. Bare --text sends the default probe text.')
		parser.add_argument('--otp', action='store_true', help='Send a login OTP instead of a text.')
		parser.add_argument('--shared', action='store_true',
			help='Send a pre-approved body template through send/shared, which reaches '
			     'numbers the free-text routes are filtered on.')
		parser.add_argument('--body', type=int, default=settings.MELIPAYAMAK_BODY_ID,
			help='Template body id for --shared, taken from MELIPAYAMAK_BODY_ID '
			     '(default %(default)s).')
		parser.add_argument('--arg', default='', metavar='ARG',
			help='The single placeholder value for --shared.')
		parser.add_argument('--request', type=int, metavar='ID',
			help='Send the notification for this ServiceRequest to its own provider; --to is ignored.')
		parser.add_argument('--check', type=int, nargs='+', metavar='RECEIPT',
			help='Report delivery for these receipt ids and send nothing.')

	def handle(self, *args, **options):
		self.force_utf8_output()
		backend = self.load_backend()

		if options['check']:
			self.report(backend, options['check'])
			return

		kinds = [name for name in ('text', 'otp', 'request', 'shared') if options[name]]
		if len(kinds) > 1:
			raise CommandError('Only one of --text, --otp, --shared or --request can be used at a time.')
		if not kinds:
			raise CommandError('Say what to send: --text, --otp, --shared or --request.')

		if options['request']:
			service_request = self.get_request(options['request'])
			self.send_text(backend, service_request.provider.phone, build_message(service_request))
			return

		phone = self.phone(options['to'])
		if options['otp']:
			self.send_otp(backend, phone)
			return
		if options['shared']:
			self.send_shared(backend, phone, options['body'], options['arg'])
			return
		self.send_text(backend, phone, options['text'] or DEFAULT_TEXT)

	@staticmethod
	def force_utf8_output():
		"""Print Persian on a console that defaulted to a legacy code page.

		Windows picks the OEM/ANSI page from the locale — `cp1256` here,
		which covers Arabic but not Persian's `ی` — so writing any real
		notification raises UnicodeEncodeError. That is worse than an ugly
		letter: the message has already gone out by then, so the receipt is
		lost behind a traceback and the send looks like a failure.
		"""
		for stream in (sys.stdout, sys.stderr):
			reconfigure = getattr(stream, 'reconfigure', None)
			if reconfigure is None:
				continue
			try:
				reconfigure(encoding='utf-8')
			except (ValueError, OSError):
				# Already read from, or a stream that will not let go of
				# its encoding; the write below is then its problem.
				pass

	def load_backend(self):
		if not settings.SMS_BACKEND:
			raise CommandError('SMS_BACKEND is not configured, so there is nothing to send with.')
		try:
			return import_string(settings.SMS_BACKEND)()
		except ImportError as exc:
			raise CommandError(f'Cannot import SMS_BACKEND {settings.SMS_BACKEND}: {exc}')

	def phone(self, value):
		if not value:
			raise CommandError('--to is required (09xxxxxxxxx).')
		try:
			return normalize_iranian_phone(value)
		except ValueError as exc:
			raise CommandError(str(exc))

	def get_request(self, pk):
		try:
			return ServiceRequest.objects.select_related('provider').get(pk=pk)
		except ServiceRequest.DoesNotExist:
			raise CommandError(f'No ServiceRequest with id {pk}.')

	def send_otp(self, backend, phone):
		try:
			# The gateway generates the code itself; the argument is only a
			# fallback for a backend that expects one, and the value that
			# comes back is the one the user will actually be asked for.
			code = backend.send_otp(phone, '00000')
		except SMSDeliveryError as exc:
			raise CommandError(str(exc))
		if code:
			self.stdout.write(self.style.SUCCESS(f'OTP sent to {phone}: {code}'))
		else:
			self.stdout.write(f'OTP sent to {phone}; this backend logs the code itself.')

	def send_text(self, backend, phone, message):
		rec_ids = self.invoke(backend, 'send_text', phone, message)
		self.stdout.write(message)
		self.announce(phone, rec_ids)

	def send_shared(self, backend, phone, body_id, arg):
		rec_ids = self.invoke(backend, 'send_shared', phone, body_id, arg)
		self.stdout.write(f'bodyId={body_id} arg={arg or "-"}')
		self.announce(phone, rec_ids)

	def invoke(self, backend, name, *args):
		method = getattr(backend, name, None)
		if method is None:
			raise CommandError(f'{settings.SMS_BACKEND} has no {name}().')
		try:
			return method(*args)
		except SMSDeliveryError as exc:
			raise CommandError(str(exc))

	def announce(self, phone, rec_ids):
		self.stdout.write(self.style.SUCCESS(f'Sent to {phone}; receipt: {self.receipts(rec_ids)}'))
		self.stdout.write(
			'A receipt only means the gateway queued it. Confirm delivery with:\n'
			f'  manage.py sms_send --check {self.receipts(rec_ids)}'
		)

	def report(self, backend, rec_ids):
		delivery_status = getattr(backend, 'delivery_status', None)
		if delivery_status is None:
			raise CommandError(
				f'{settings.SMS_BACKEND} cannot read delivery reports; '
				'use accounts.sms.MeliPayamakSMSBackend for --check.'
			)
		try:
			rows = delivery_status(rec_ids)
		except SMSDeliveryError as exc:
			raise CommandError(str(exc))

		undelivered = 0
		for row in rows:
			status = row['status'] or 'بدون متن'
			line = f'{row["rec_id"]} → {status} (code {row["code"]})'
			meaning = DELIVERY_CODES.get(row['code'])
			if meaning:
				line += f' — {meaning}'
			if row['code'] == 0:
				self.stdout.write(self.style.SUCCESS(line))
			else:
				undelivered += 1
				self.stdout.write(self.style.WARNING(line))

		if undelivered:
			self.stdout.write(
				self.style.WARNING(
					f'{undelivered} of {len(rows)} not confirmed delivered. The send side answers '
					'عملیات موفق for a message it only queued, so check the MeliPayamak balance '
					'and the sender line before trusting a receipt.'
				)
			)

	@staticmethod
	def receipts(rec_ids):
		return ' '.join(str(rec_id) for rec_id in rec_ids)
