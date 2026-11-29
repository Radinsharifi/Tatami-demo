"""Server-side client for Neshan's map services (PRD item 6, API only).

Calls, all `GET`:

- address → coordinates:  /v6/geocoding?address=...   (Service Key in the
  `Api-Key` header)
- coordinates → address:  /v5/reverse?lat=...&lng=...  (same header)
- rendered map image:     /v5/static?key=...&latitude=...  — this one's
  contract puts the key in the query string, so the URL must never reach
  the browser: views proxy the bytes through a Django route instead of
  linking here.

Endpoint versions were taken from Neshan's latest docs (they bump the path
version when the contract changes — the old2020 client used /v2/reverse), so
re-check `platform.neshan.org/docs/api/` if calls start 404ing. Nothing in
this module writes to the database; callers decide what to do with the
result.
"""
import json
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings

BASE_URL = 'https://api.neshan.org'
GEOCODING_PATH = '/v6/geocoding'
REVERSE_PATH = '/v5/reverse'
STATIC_PATH = '/v5/static'
REQUEST_TIMEOUT = 10

# The Gym model stores coordinates as Decimal(…, 14); Neshan returns full
# double precision, so keep everything that fits the column.
COORD_PRECISION = Decimal('0.00000000000001')


class GeocodingError(Exception):
	"""No key configured, the service refused, or it could not be reached."""


def geocode(address):
	"""Written address → `{'lat': Decimal, 'lng': Decimal}` (6 decimal places).

	Raises `GeocodingError` for an empty address, a missing key, or any
	service failure; there is no silent-None path, so callers can't mistake
	"failed" for "no match".
	"""
	address = (address or '').strip()
	if not address:
		raise GeocodingError('آدرس خالی است.')

	payload = _get_json(GEOCODING_PATH, {'address': address})
	location = payload.get('location') or {}
	try:
		return {
			'lat': Decimal(str(location['y'])).quantize(COORD_PRECISION),
			'lng': Decimal(str(location['x'])).quantize(COORD_PRECISION),
		}
	except (KeyError, InvalidOperation, ValueError) as exc:
		raise GeocodingError('پاسخ سرویس نشان مختصات معتبری نداشت.') from exc


def reverse_geocode(lat, lng):
	"""Coordinates → Neshan's location payload (`formatted_address`, `city`,
	`state`, `neighbourhood`, traffic-zone flags, …). Raises `GeocodingError`
	like `geocode`."""
	return _get_json(REVERSE_PATH, {'lat': lat, 'lng': lng})


def fetch_static_map(lat, lng, *, zoom=16, width=640, height=400, marker='red'):
	"""Coordinates → Neshan's rendered map image as `(bytes, content_type)`.

	Unlike the JSON endpoints the key travels as a `key=` query parameter
	(that is this service's contract), so the request URL is sensitive:
	calling views must proxy these bytes from our own route and never
	expose the upstream link. Raises `GeocodingError` like the others.
	"""
	if not settings.NESHAN_API_KEY:
		raise GeocodingError(
			'کلید سرویس نشان (NESHAN_API_KEY) پیکربندی نشده است.'
		)

	params = urlencode({
		'key': settings.NESHAN_API_KEY,
		'zoom': zoom,
		'latitude': lat,
		'longitude': lng,
		'width': width,
		'height': height,
		'style': 'light',
		'marker': marker,
	})
	request = Request(f'{BASE_URL}{STATIC_PATH}?{params}')
	try:
		response = urlopen(request, timeout=REQUEST_TIMEOUT)
		body = response.read()
	except HTTPError as exc:
		raise GeocodingError(_describe_error(exc)) from exc
	except (URLError, TimeoutError, OSError) as exc:
		raise GeocodingError(f'دسترسی به سرویس نشان ممکن نشد: {exc}') from exc

	content_type = response.headers.get_content_type()
	if not str(content_type).startswith('image/'):
		raise GeocodingError('پاسخ سرویس نقشه استاتیک تصویر نبود.')
	return body, content_type


def _get_json(path, params):
	if not settings.NESHAN_API_KEY:
		raise GeocodingError(
			'کلید سرویس نشان (NESHAN_API_KEY) پیکربندی نشده است.'
		)

	request = Request(
		f'{BASE_URL}{path}?{urlencode(params)}',
		headers={'Api-Key': settings.NESHAN_API_KEY},
	)
	try:
		body = urlopen(request, timeout=REQUEST_TIMEOUT).read()
	except HTTPError as exc:
		# Neshan answers errors with an HTTP status plus a JSON body that
		# names the reason (LimitExceeded, RateExceeded, KeyNotFound, …).
		raise GeocodingError(_describe_error(exc)) from exc
	except (URLError, TimeoutError, OSError) as exc:
		raise GeocodingError(f'دسترسی به سرویس نشان ممکن نشد: {exc}') from exc

	try:
		payload = json.loads(body)
	except ValueError as exc:
		raise GeocodingError('پاسخ نامعتبر از سرویس نشان.') from exc

	if not isinstance(payload, dict) or payload.get('status') != 'OK':
		status = payload.get('status') if isinstance(payload, dict) else None
		raise GeocodingError(f'سرویس نشان خطا داد: {status or "نامشخص"}')
	return payload


def _describe_error(exc):
	try:
		status = json.loads(exc.read()).get('status')
	except ValueError:
		status = None
	return f'سرویس نشان خطا داد: {status or "نامشخص"} (HTTP {exc.code})'
