from django.db.models import Q
from django.shortcuts import get_object_or_404, render

from .models import BlogCategory, BlogTag, Post


def post_list(request):
	"""Public index: published posts, optionally narrowed by search,
	category and tag.

	All three filters are optional and combinable. An unknown or
	deactivated category/tag renders the empty state rather than a 404, so
	a stale link from an old post or a search engine never breaks the page.
	"""
	query = request.GET.get('q', '').strip()
	category_slug = request.GET.get('category', '').strip()
	tag_slug = request.GET.get('tag', '').strip()

	posts = (
		Post.objects.filter(is_published=True)
		.select_related('author', 'category')
		.prefetch_related('tags')
	)

	if query:
		# Tag names are included so a post can be found by what it is
		# labelled with; `distinct()` cancels the extra M2M join rows.
		posts = posts.filter(
			Q(title__icontains=query)
			| Q(excerpt__icontains=query)
			| Q(body__icontains=query)
			| Q(tags__name__icontains=query)
		).distinct()

	active_category = None
	if category_slug:
		active_category = BlogCategory.objects.filter(
			slug=category_slug,
			is_active=True,
		).first()
		posts = posts.filter(category=active_category) if active_category else posts.none()

	active_tag = None
	if tag_slug:
		active_tag = BlogTag.objects.filter(slug=tag_slug).first()
		posts = posts.filter(tags=active_tag) if active_tag else posts.none()

	return render(
		request,
		'blog/post_list.html',
		{
			'posts': posts,
			'query': query,
			'active_category': active_category,
			'active_tag': active_tag,
			'has_filters': bool(query or category_slug or tag_slug),
			'categories': BlogCategory.objects.filter(
				is_active=True,
				posts__is_published=True,
			).distinct(),
			'tags': BlogTag.objects.filter(posts__is_published=True)
			.distinct()
			.order_by('name'),
		},
	)


def post_detail(request, slug):
	"""One post; drafts and unpublished rows are simply not found.

	Links to other parts of the site are resolved here so the template
	never sees a reference whose target vanished or went private.
	"""
	post = get_object_or_404(
		Post.objects.prefetch_related('tags'),
		slug=slug,
		is_published=True,
	)
	references = [
		reference
		for reference in post.references.select_related('content_type')
		if reference.resolve() is not None
	]
	return render(
		request,
		'blog/post_detail.html',
		{'post': post, 'references': references},
	)
