from django.contrib import messages
from django.contrib.auth.decorators import login_required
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


def _detail_context(provider, form=None):
	"""Shared render context, so an invalid POST re-renders the exact page
	the GET shows, with the bound form and its errors attached."""
	return {
		'provider': provider,
		'form': form or ContactRequestForm(),
	}


def detail(request, provider_id):
	"""One active provider with its full information and the request form."""
	provider = get_object_or_404(Provider, pk=provider_id, is_active=True)
	return render(request, 'providers/detail.html', _detail_context(provider))


@login_required
@require_POST
def request_contact(request, provider_id):
	"""Record a contact request and text the provider.

	The request row is written first and never rolled back for a delivery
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
		return render(request, 'providers/detail.html', _detail_context(provider, form))

	service_request = form.save()
	service_request.notified = send_request_notification(service_request)
	service_request.save(update_fields=['notified'])

	messages.success(
		request,
		'درخواست شما ثبت شد؛ تاتامی پلاس به‌زودی برای هماهنگی با شما تماس می‌گیرد.',
	)
	return redirect('providers:detail', provider_id=provider.pk)
