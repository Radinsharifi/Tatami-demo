import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import User

from .access import gym_or_redirect
from .forms import GymCoachPlaceholderForm, GymForm, LinkCoachForm
from .geocoding import GeocodingError, fetch_static_map
from .models import Gym
from .services import create_gym

logger = logging.getLogger(__name__)

# A pin's tile never changes, so one upstream fetch can serve every page
# view of that club (locmem per process; a shared cache scales this too).
MAP_CACHE_TIMEOUT = 30 * 24 * 60 * 60


def _panel_context(gym, *, placeholder_form=None, link_form=None):
	"""Shared dashboard context, including the empty-state sections.

	Both coach and student lists exist even when empty: an empty roster
	must render, not break, the panel.
	"""
	return {
		'gym': gym,
		'working_hours': gym.working_hours.all(),
		'linked_coaches': gym.coaches.select_related('user'),
		'placeholders': gym.coach_placeholders.all(),
		'student_count': gym.student_links.count(),
		'placeholder_form': placeholder_form or GymCoachPlaceholderForm(),
		'link_form': link_form or LinkCoachForm(),
	}


def directory(request):
	"""Public list of clubs. Only `active` clubs appear: an owner-created
	club stays `pending` until the team flips its status in Django Admin."""
	active = Gym.objects.filter(status=Gym.Status.ACTIVE)
	return render(request, 'gyms/directory.html', {'gyms': active})


def detail(request, gym_id):
	"""One active club, showing all of its data.

	The linked-coach filter mirrors the coaches-directory publication rule
	using plain status strings, so `gyms` never imports `coaches`.
	"""
	gym = get_object_or_404(Gym, pk=gym_id, status=Gym.Status.ACTIVE)
	return render(request, 'gyms/detail.html', {
		'gym': gym,
		'working_hours': gym.working_hours.all(),
		'linked_coaches': gym.coaches.filter(
			status__in=('approved', 'published'),
			is_published=True,
		).select_related('user'),
		'placeholders': gym.coach_placeholders.all(),
		'student_count': gym.student_links.count(),
	})


def map_image(request, gym_id):
	"""Neshan's static map for one club, served from our own URL.

	Public exactly like `detail` (active clubs only), plus the signed-in
	owner/staff for a `pending` club so the panel can show it too. The
	browser only ever sees `/gyms/<id>/map/` — the upstream URL carries
	the Service Key and stays on the server. Failures answer 503 and are
	never cached, so the template's `onerror` can drop the figure and a
	later view retries.
	"""
	gym = get_object_or_404(Gym, pk=gym_id)
	user = request.user
	if gym.status != Gym.Status.ACTIVE and not (user.is_staff or user == gym.owner):
		raise Http404
	if gym.latitude is None or gym.longitude is None:
		raise Http404

	cache_key = f'gyms:map:{gym.pk}:{gym.latitude}:{gym.longitude}'
	tile = cache.get(cache_key)
	if tile is None:
		try:
			tile = fetch_static_map(gym.latitude, gym.longitude)
		except GeocodingError as exc:
			# Say why on the console — a bare "Service Unavailable" made
			# a missing key and a Neshan refusal look identical.
			logger.warning('Neshan static map failed for gym %s: %s', gym_id, exc)
			return HttpResponse(status=503)
		cache.set(cache_key, tile, MAP_CACHE_TIMEOUT)

	body, content_type = tile
	response = HttpResponse(body, content_type=content_type)
	response['Cache-Control'] = 'public, max-age=86400'
	return response


@login_required
def create(request):
	"""Flow one of the PRD: the owner's first club, created right after OTP."""
	if request.user.role != User.Role.GYM:
		raise PermissionDenied

	existing = Gym.objects.filter(owner=request.user).first()
	if existing is not None:
		return redirect('gyms:panel')

	if request.method == 'POST':
		form = GymForm(request.POST)
		if form.is_valid():
			# `form.instance` carries the model-clean normalization (phone);
			# `cleaned_data` would pass the raw input straight to the DB.
			instance = form.instance
			gym = create_gym(
				owner=request.user,
				created_by=request.user,
				status=Gym.Status.PENDING,
				name=instance.name,
				phone=instance.phone,
				address=instance.address,
				latitude=instance.latitude,
				longitude=instance.longitude,
			)
			messages.success(request, 'باشگاه شما ساخته شد.')
			return redirect('gyms:panel')
	else:
		form = GymForm()

	return render(request, 'gyms/create.html', {'form': form})


@login_required
def panel(request):
	gym, redirect_response = gym_or_redirect(request)
	if gym is None:
		return redirect_response
	return render(request, 'gyms/panel.html', _panel_context(gym))


@login_required
@require_POST
def coach_placeholder_add(request):
	"""A roster entry for a coach who has not joined the app yet."""
	gym, redirect_response = gym_or_redirect(request)
	if gym is None:
		return redirect_response

	form = GymCoachPlaceholderForm(request.POST)
	if form.is_valid():
		phone = form.cleaned_data.get('phone') or ''
		if phone and gym.coach_placeholders.filter(phone=phone).exists():
			form.add_error('phone', 'مربی دیگری با این شماره در فهرست باشگاه ثبت شده است.')
		else:
			placeholder = form.save(commit=False)
			placeholder.gym = gym
			placeholder.save()
			messages.success(request, 'مربی به فهرست باشگاه اضافه شد.')
			return redirect('gyms:panel')

	messages.error(request, 'اطلاعات مربی را بررسی کنید.')
	return render(request, 'gyms/panel.html', _panel_context(gym, placeholder_form=form))


@login_required
@require_POST
def coach_placeholder_remove(request, pk):
	gym, redirect_response = gym_or_redirect(request)
	if gym is None:
		return redirect_response

	placeholder = gym.coach_placeholders.filter(pk=pk).first()
	if placeholder is None:
		raise Http404
	placeholder.delete()
	messages.success(request, 'مربی از فهرست باشگاه حذف شد.')
	return redirect('gyms:panel')


@login_required
@require_POST
def coach_link(request):
	"""Attach an existing coach account to this club, looked up by phone.

	The lookup stays inside `gyms`: the account comes from `accounts` and the
	reverse `portfolio` relation is read at runtime, so `gyms` never imports
	`coaches` (dependency: coaches → gyms only).
	"""
	gym, redirect_response = gym_or_redirect(request)
	if gym is None:
		return redirect_response

	form = LinkCoachForm(request.POST)
	if form.is_valid():
		phone = form.cleaned_data['phone']
		user = User.objects.filter(phone=phone, role=User.Role.COACH).first()
		if user is None:
			form.add_error(
				'phone',
				'مربی‌ای با این شماره در تاتامی پلاس ثبت نشده است؛ در صورت نیاز به‌صورت متنی اضافه کنید.',
			)
		else:
			portfolio = getattr(user, 'portfolio', None)
			if portfolio is None:
				form.add_error('phone', 'این حساب هنوز پورتفولیوی مربیگری ثبت نکرده است.')
			elif portfolio.gym_id == gym.pk:
				messages.info(request, 'این مربی قبلاً به باشگاه شما متصل شده است.')
				return redirect('gyms:panel')
			elif portfolio.gym_id is not None:
				form.add_error('phone', 'این مربی به باشگاه دیگری متصل است.')
			else:
				portfolio.gym = gym
				portfolio.save(update_fields=['gym', 'updated_at'])
				messages.success(request, 'مربی به باشگاه شما متصل شد.')
				return redirect('gyms:panel')

	messages.error(request, 'شمارهٔ مربی را بررسی کنید.')
	return render(request, 'gyms/panel.html', _panel_context(gym, link_form=form))


@login_required
@require_POST
def coach_unlink(request, pk):
	gym, redirect_response = gym_or_redirect(request)
	if gym is None:
		return redirect_response

	portfolio = gym.coaches.filter(pk=pk).first()
	if portfolio is None:
		raise Http404
	portfolio.gym = None
	portfolio.save(update_fields=['gym', 'updated_at'])
	messages.success(request, 'اتصال مربی به باشگاه برداشته شد.')
	return redirect('gyms:panel')
