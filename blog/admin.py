from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links

from .models import LINKABLE, BlogCategory, BlogTag, Post, PostReference


def unique_slug(model, instance, source, fallback='post'):
	"""A unique Unicode slug derived from `source`, suffixing 2, 3, …

	Shared by the post, category and tag admins; Persian titles are kept
	by `allow_unicode=True` and a title that slugifies to nothing (all
	punctuation) still lands on `fallback` instead of an empty slug.
	"""
	base = slugify(source, allow_unicode=True) or fallback
	slug = base
	suffix = 2
	while model.objects.filter(slug=slug).exclude(pk=instance.pk).exists():
		slug = f'{base}-{suffix}'
		suffix += 1
	return slug


@admin.register(BlogCategory)
class BlogCategoryAdmin(admin.ModelAdmin):
	list_display = ('name', 'slug', 'is_active', 'sort_order')
	list_editable = ('is_active', 'sort_order')
	search_fields = ('name', 'slug')
	fields = ('name', 'slug', 'is_active', 'sort_order')

	def save_model(self, request, obj, form, change):
		if not obj.slug:
			obj.slug = unique_slug(BlogCategory, obj, obj.name, fallback='category')
		super().save_model(request, obj, form, change)


@admin.register(BlogTag)
class BlogTagAdmin(admin.ModelAdmin):
	list_display = ('name', 'slug')
	search_fields = ('name',)
	fields = ('name', 'slug')

	def save_model(self, request, obj, form, change):
		if not obj.slug:
			obj.slug = unique_slug(BlogTag, obj, obj.name, fallback='tag')
		super().save_model(request, obj, form, change)


class PostReferenceInline(admin.TabularInline):
	"""Pick a target from the four linkable types, by id.

	Only `LINKABLE`'s content types are offered, so a post can never point
	at something the public page would not know how to render.
	"""

	model = PostReference
	extra = 1
	fields = ('content_type', 'object_id')
	verbose_name = 'پیوند مرتبط'
	verbose_name_plural = 'پیوندهای مرتبط'

	def formfield_for_foreignkey(self, db_field, request, **kwargs):
		if db_field.name == 'content_type':
			conditions = Q()
			for app_label, model in LINKABLE:
				conditions |= Q(app_label=app_label, model=model)
			kwargs['queryset'] = ContentType.objects.filter(conditions).order_by(
				'app_label',
				'model',
			)
		return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
	list_display = ('title', 'category', 'author', 'is_published', 'published_at', 'updated_at')
	list_editable = ('is_published',)
	list_filter = ('is_published', 'category', ('published_at', JDateFieldListFilter))
	search_fields = ('title', 'slug', 'excerpt', 'body', 'tags__name', 'author__phone')
	list_select_related = ('category', 'author')
	autocomplete_fields = ('category', 'author')
	fields = (
		'title',
		'slug',
		'category',
		'tags',
		'excerpt',
		'meta_title',
		'meta_description',
		'body',
		'cover',
		'author',
		'is_published',
		'published_at',
		'created_at',
		'updated_at',
	)
	readonly_fields = ('created_at', 'updated_at')
	filter_horizontal = ('tags',)
	inlines = [PostReferenceInline]

	def save_model(self, request, obj, form, change):
		if not obj.slug:
			obj.slug = unique_slug(Post, obj, obj.title)
		if obj.is_published and not obj.published_at:
			# The first publish stamps the date; later edits keep it.
			obj.published_at = timezone.now()
		if not obj.author_id:
			obj.author = request.user
		super().save_model(request, obj, form, change)


@register_links
def _post_relations(user):
	return [{
		'label': 'یادداشت‌های وبلاگ',
		'count': Post.objects.filter(author=user).count(),
		'url': reverse('admin:blog_post_changelist') + f'?q={user.phone}',
	}]
