import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import ContactRequestForm
from .models import Provider, ServiceCategory, ServiceRequest
from .services import send_request_notification


def directory(request):
	"""Public list of providers; `is_active` is the only visibility gate.

	The category filter is a plain query parameter (`?category=<slug>`)
	so an unknown or deactivated category degrades to an empty list
	instead of a 404 — the taxonomy lives in the database and changes
	without a deploy.
	"""
	categories = ServiceCategory.objects.filter(is_active=True)
	providers = Provider.objects.filter(is_active=True).select_related('category')

	active_category = (request.GET.get('category') or '').strip()
	if active_category:
		# A deactivated category stops being browsable too: its slug no
		# longer matches, so a stale link degrades to the empty state.
		providers = providers.filter(
			category__slug=active_category,
			category__is_active=True,
		)

	return render(request, 'providers/directory.html', {
		'categories': categories,
		'active_category': active_category,
		'providers': providers,
	})


def _detail_context(provider, form=None, idempotency_key=None):
	"""Shared render context, so an invalid POST re-renders the exact page
	the GET shows, with the bound form and its errors attached.

	`idempotency_key` travels both ways: the GET mints a fresh UUID for
	the form, and an invalid POST hands the submitted one back so a
	corrected retry still collapses into a single request."""
	return {
		'provider': provider,
		'form': form or ContactRequestForm(),
		'idempotency_key': idempotency_key,
	}


def _submitted_key(request):
	"""The idempotency key the client actually posted.

	A valid submitted key is carried into the re-render unchanged, so
	fixing a bad phone does not lose it. A missing or malformed key can
	never be stored (the form already rejected it), so it is replaced
	by a fresh UUID — otherwise the corrected resubmit would keep failing
	validation forever."""
	raw = (request.POST.get('idempotency_key') or '').strip()
	try:
		return uuid.UUID(raw)
	except ValueError:
		return uuid.uuid4()


def detail(request, provider_id):
	"""One active provider with its full information and the request form."""
	provider = get_object_or_404(Provider, pk=provider_id, is_active=True)
	return render(
		request,
		'providers/detail.html',
		_detail_context(provider, idempotency_key=uuid.uuid4()),
	)


@login_required
@require_POST
def request_contact(request, provider_id):
	"""Record a contact request and text the provider.

	The form owns an idempotency key: a second click on the same form
	re-posts the same UUID, `get_or_create` finds the existing row, no
	second SMS goes out, and the visitor still gets the same success
	reply. The row is written first and never rolled back for a delivery
	problem: `services.send_request_notification` reports success or
	failure, the result is stored on `ServiceRequest.notified`, and the
	visitor always gets a confirmation that their request is on file.
	An invalid form re-renders the detail page with field errors and
	creates nothing.
	"""
	provider = get_object_or_404(Provider, pk=provider_id, is_active=True)
	form = ContactRequestForm(
		request.POST,
		instance=ServiceRequest(provider=provider, requester=request.user),
	)
	if not form.is_valid():
		messages.error(request, 'درخواست ارسال نشد؛ شمارهٔ تماس معتبر وارد کنید.')
		return render(
			request,
			'providers/detail.html',
			_detail_context(provider, form, idempotency_key=_submitted_key(request)),
		)

	# One atomic block: a crash mid-insert must never leave a
	# half-written row; `get_or_create` absorbs the duplicate-click
	# race internally through its own savepoint.
	with transaction.atomic():
		service_request, created = ServiceRequest.objects.get_or_create(
			idempotency_key=form.cleaned_data['idempotency_key'],
			defaults={
				'provider': provider,
				'requester': request.user,
				'phone': form.cleaned_data['phone'],
				'message': form.cleaned_data['message'],
			},
		)
	if created:
		# Only the first posting texts the provider: a resubmit of the
		# same form reuses the row above and sends nothing.
		service_request.notified = send_request_notification(service_request)
		service_request.save(update_fields=['notified'])

	messages.success(
		request,
		'درخواست شما ثبت شد؛ تاتامی پلاس به‌زودی برای هماهنگی با شما تماس می‌گیرد.',
	)
	return redirect('providers:detail', provider_id=provider.pk)
