from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.urls import NoReverseMatch, reverse
from django_jalali.db import models as jmodels


# The only things a post may point at, keyed the way `ContentType` stores
# them. One table drives three places: the admin's type dropdown, the public
# URL of the target, and whether that target is currently visible. The values
# are plain field lookups and URL *names* — never imports — so `blog` keeps
# zero dependencies on other project apps (AGENTS.md forbids importing
# `providers` at all) and adding a linkable type stays a one-line change.
LINKABLE = {
	('providers', 'provider'): {
		'url': 'providers:detail',
		'arg': 'pk',
		'label': 'خدمات تخصصی',
		'visible': {'is_active': True},
	},
	('gyms', 'gym'): {
		'url': 'gyms:detail',
		'arg': 'pk',
		'label': 'باشگاه ورزشی',
		'visible': {'status': 'active'},
	},
	('club', 'course'): {
		'url': 'club:course_detail',
		'arg': 'slug',
		'label': 'دورهٔ باشگاه مجازی',
		'visible': {'status': 'published'},
	},
	('quiz', 'quiz'): {
		'url': 'quiz:detail',
		'arg': 'slug',
		'label': 'آزمون',
		'visible': {'status': 'published'},
	},
}


class BlogCategory(models.Model):
	"""One row per weblog group («تغذیه», «تمرین», «اخبار»…).

	Taxonomy is data, not code: the team adds, renames, reorders and
	deactivates categories in Django Admin, and the list page renders
	whatever active rows exist. Deleting a category never breaks a post —
	the FK is `SET_NULL`, so the post keeps rendering and simply drops out
	of the category filter.
	"""

	objects = jmodels.jManager()

	name = models.CharField('نام دسته‌بندی', max_length=100)
	# Persian letters are allowed, so the filter arrives as a query string
	# value rather than an ASCII-only path converter. Blank on purpose: the
	# admin derives it from the name, exactly like a post's slug.
	slug = models.SlugField(
		'اسلاگ',
		max_length=100,
		unique=True,
		blank=True,
		allow_unicode=True,
	)
	is_active = models.BooleanField('نمایش در سایت', default=True)
	sort_order = models.PositiveSmallIntegerField('ترتیب نمایش', default=0)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)

	class Meta:
		verbose_name = 'دسته‌بندی وبلاگ'
		verbose_name_plural = 'دسته‌بندی‌های وبلاگ'
		ordering = ['sort_order', 'name']

	def __str__(self):
		return self.name


class BlogTag(models.Model):
	"""A free label; a post carries any number of them.

	Separate from the category on purpose: categories are a small curated
	set with a sort order, tags are open-ended and drive the tag filter.
	"""

	objects = jmodels.jManager()

	name = models.CharField('نام برچسب', max_length=100)
	# Blank on purpose: the admin derives it from the name.
	slug = models.SlugField(
		'اسلاگ',
		max_length=100,
		unique=True,
		blank=True,
		allow_unicode=True,
	)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)

	class Meta:
		verbose_name = 'برچسب وبلاگ'
		verbose_name_plural = 'برچسب‌های وبلاگ'
		ordering = ['name']

	def __str__(self):
		return self.name


class Post(models.Model):
	"""A weblog entry.

	Written and published from Django Admin only — there is no public
	submission path. `is_published` is the single gate the public views
	check, and `published_at` is stamped the first time a post goes live.

	The SEO fields are optional overrides: when they are blank the
	templates fall back to the title and the excerpt, so posts written
	before they existed render exactly as they always did.
	"""

	objects = jmodels.jManager()

	title = models.CharField('عنوان', max_length=200)
	slug = models.SlugField(
		'شناسهٔ نشانی',
		max_length=200,
		unique=True,
		blank=True,
		allow_unicode=True,
	)
	category = models.ForeignKey(
		BlogCategory,
		verbose_name='دسته‌بندی',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='posts',
	)
	tags = models.ManyToManyField(
		BlogTag,
		verbose_name='برچسب‌ها',
		blank=True,
		related_name='posts',
	)
	excerpt = models.TextField('خلاصه', blank=True)
	meta_title = models.CharField(
		'عنوان SEO',
		max_length=70,
		blank=True,
		help_text='خالی بگذارید تا از عنوان مقاله استفاده شود.',
	)
	meta_description = models.CharField(
		'توضیح SEO',
		max_length=160,
		blank=True,
		help_text='خالی بگذارید تا از خلاصهٔ مقاله استفاده شود.',
	)
	body = models.TextField('متن')
	cover = models.ImageField('تصویر شاخص', upload_to='blog/covers/%Y/%m/', blank=True)
	author = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		verbose_name='نویسنده',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='blog_posts',
	)
	is_published = models.BooleanField('منتشر شود', default=False)
	published_at = jmodels.jDateTimeField('زمان انتشار', null=True, blank=True)
	created_at = jmodels.jDateTimeField('زمان ایجاد', auto_now_add=True)
	updated_at = jmodels.jDateTimeField('آخرین ویرایش', auto_now=True)

	class Meta:
		verbose_name = 'پست وبلاگ'
		verbose_name_plural = 'پست‌های وبلاگ'
		ordering = ['-published_at', '-created_at']

	def __str__(self):
		return self.title


class PostReference(models.Model):
	"""A link from a post to a provider, a gym, a course or a quiz.

	`content_type` + `object_id` rather than four foreign keys: it keeps
	`blog` free of imports from apps it must not depend on, and the admin
	only ever offers the types listed in `LINKABLE`. A reference whose
	target is deleted, hidden or unpublished resolves to nothing, so the
	public page silently drops it instead of leaking a title.
	"""

	post = models.ForeignKey(
		Post,
		verbose_name='مقاله',
		on_delete=models.CASCADE,
		related_name='references',
	)
	content_type = models.ForeignKey(
		ContentType,
		verbose_name='نوع محتوا',
		on_delete=models.CASCADE,
	)
	object_id = models.PositiveIntegerField('شناسهٔ محتوا')
	target = GenericForeignKey('content_type', 'object_id')

	class Meta:
		verbose_name = 'پیوند مرتبط'
		verbose_name_plural = 'پیوندهای مرتبط'
		ordering = ['pk']

	def __str__(self):
		return f'{self.post_id} → {self.content_type}:{self.object_id}'

	@property
	def config(self):
		"""How to show and reach this type, or None if it is not linkable."""
		return LINKABLE.get((self.content_type.app_label, self.content_type.model))

	def resolve(self):
		"""The linked object, or None when it is gone or no longer public."""
		config = self.config
		if config is None:
			return None
		try:
			target = self.target
		except (ObjectDoesNotExist, ValueError):
			return None
		if target is None:
			return None
		for field, expected in config['visible'].items():
			if getattr(target, field, None) != expected:
				return None
		return target

	def get_absolute_url(self):
		"""The target's public URL, or None so the template can skip it."""
		target = self.resolve()
		if target is None or self.config is None:
			return None
		try:
			return reverse(self.config['url'], args=[getattr(target, self.config['arg'])])
		except NoReverseMatch:
			return None
