from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse
from django.utils.text import slugify

from .admin import PostAdmin
from .models import BlogCategory, BlogTag, Post, PostReference


def make_post(**extra):
	defaults = {
		'title': 'تمرین پایه',
		'body': 'متن آزمایشی آزمایشی',
		'is_published': True,
	}
	defaults.update(extra)
	return Post.objects.create(**defaults)


def make_category(**extra):
	defaults = {'name': 'تغذیه', 'slug': 'nutrition', 'is_active': True}
	defaults.update(extra)
	return BlogCategory.objects.create(**defaults)


def make_tag(**extra):
	defaults = {'name': 'مکمل', 'slug': 'supplement'}
	defaults.update(extra)
	return BlogTag.objects.create(**defaults)


def make_target(app_label, model, **fields):
	"""Build a linked object without importing that app.

	`blog` must not depend on other project apps (AGENTS.md singles out
	`providers`), and going through `ContentType` keeps the tests honest
	about that: even the test module never imports them.
	"""
	content_type = ContentType.objects.get(app_label=app_label, model=model)
	return content_type.model_class().objects.create(**fields)


class BlogViewTests(TestCase):
	def test_list_renders_and_shows_only_published_posts(self):
		make_post(slug='published-post')
		make_post(title='پیش‌نویس', slug='draft-post', is_published=False)

		response = self.client.get(reverse('blog:list'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'تمرین پایه')
		self.assertNotContains(response, 'پیش‌نویس')

	def test_detail_renders_a_published_post(self):
		post = make_post(slug='published-post', excerpt='خلاصهٔ کوتاه')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'متن آزمایشی آزمایشی')
		self.assertContains(response, 'خلاصهٔ کوتاه')

	def test_drafts_and_unknown_slugs_are_404(self):
		post = make_post(slug='draft-post', is_published=False)

		self.assertEqual(
			self.client.get(reverse('blog:detail', args=[post.slug])).status_code,
			404,
		)
		self.assertEqual(
			self.client.get(reverse('blog:detail', args=['nope'])).status_code,
			404,
		)

	def test_a_persian_slug_round_trips_through_the_url(self):
		post = make_post(slug='تمرین-پایه')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'تمرین پایه')

	def test_the_header_links_to_the_weblog(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, reverse('blog:list'))


class BlogAdminTests(TestCase):
	def make_superuser(self):
		staff = get_user_model().objects.create_superuser(
			phone='09120000170',
			password='Safe-Training-Password-914!',
		)
		self.client.force_login(staff)
		return staff

	def test_admin_list_and_add_views_render(self):
		self.make_superuser()

		response = self.client.get(reverse('admin:blog_post_changelist'))
		self.assertEqual(response.status_code, 200)

		response = self.client.get(reverse('admin:blog_post_add'))
		self.assertEqual(response.status_code, 200)

	def test_admin_add_derives_the_slug_and_stamps_publication(self):
		staff = self.make_superuser()

		response = self.client.post(reverse('admin:blog_post_add'), {
			'title': 'تمرین صبحگاهی',
			'slug': '',
			'excerpt': '',
			'body': 'متن مطلب',
			'author': '',
			'is_published': 'on',
			'published_at': '',
			# The reference inline is part of the form now, so its
			# management data has to be present even when nothing is linked.
			'references-TOTAL_FORMS': '0',
			'references-INITIAL_FORMS': '0',
			'references-MIN_NUM_FORMS': '0',
			'references-MAX_NUM_FORMS': '1000',
		})

		self.assertRedirects(response, reverse('admin:blog_post_changelist'))
		post = Post.objects.get()
		self.assertEqual(post.slug, slugify(post.title, allow_unicode=True))
		self.assertIsNotNone(post.published_at)
		self.assertEqual(post.author, staff)

	def test_saving_a_draft_leaves_it_unpublished(self):
		self.make_superuser()

		self.client.post(reverse('admin:blog_post_add'), {
			'title': 'پیش‌نویس',
			'slug': 'draft-post',
			'excerpt': '',
			'body': 'متن',
			'author': '',
			'published_at': '',
			'references-TOTAL_FORMS': '0',
			'references-INITIAL_FORMS': '0',
			'references-MIN_NUM_FORMS': '0',
			'references-MAX_NUM_FORMS': '1000',
		})

		post = Post.objects.get()
		self.assertFalse(post.is_published)
		self.assertIsNone(post.published_at)
		self.assertFalse(self.client.get(reverse('blog:list')).__contains__('پیش‌نویس'))


class CardListTests(TestCase):
	def test_the_list_renders_a_card_grid_with_the_cover(self):
		# The cover name is written straight to the row: it is what a post
		# looks like once the file already lives on the server, and it keeps
		# this test from creating (and then deleting) a file on disk.
		post = make_post(slug='with-cover', title='مطلب با تصویر')
		Post.objects.filter(pk=post.pk).update(
			cover='blog/covers/2024/01/legacy.jpg',
		)
		post.refresh_from_db()

		response = self.client.get(reverse('blog:list'))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, 'blog/post_list.html')
		self.assertContains(response, 'product-grid')
		self.assertContains(response, post.cover.url)
		self.assertContains(response, 'مطلب با تصویر')

	def test_a_post_without_a_cover_still_renders_a_card(self):
		make_post(slug='coverless', title='مطلب بدون تصویر')

		response = self.client.get(reverse('blog:list'))

		self.assertContains(response, 'مطلب بدون تصویر')
		self.assertContains(response, 'مطلب وبلاگ')

	def test_the_search_form_and_the_filter_links_are_present(self):
		category = make_category()
		tag = make_tag()
		# Chips are only offered for content that actually exists, so every
		# link on this page leads somewhere with at least one post in it.
		post = make_post(slug='chip-post')
		post.category = category
		post.save()
		post.tags.add(tag)

		response = self.client.get(reverse('blog:list'))

		self.assertContains(response, 'name="q"')
		self.assertContains(response, reverse('blog:list') + '?category=nutrition')
		self.assertContains(response, '#مکمل')


class SearchAndFilterTests(TestCase):
	def setUp(self):
		self.nutrition = make_post(
			title='تغذیهٔ ورزشکار',
			slug='nutrition-post',
		)
		self.supplements = make_post(
			title='مطلب دوم',
			slug='supplements-post',
			body='متنی دربارهٔ مکمل‌ها و زمان مصرف',
		)
		self.tagged = make_post(title='مطلب سوم', slug='tagged-post')
		self.tagged.tags.add(make_tag(name='ویتامین', slug='vitamin'))
		self.category = make_category()
		self.nutrition.category = self.category
		self.nutrition.save()

	def _slugs(self, query):
		response = self.client.get(reverse('blog:list') + query)
		self.assertEqual(response.status_code, 200)
		return sorted(post.slug for post in response.context['posts'])

	def test_search_matches_the_title(self):
		self.assertEqual(self._slugs('?q=تغذیه'), ['nutrition-post'])

	def test_search_matches_the_body(self):
		self.assertEqual(self._slugs('?q=مکمل'), ['supplements-post'])

	def test_search_matches_a_tag_name(self):
		# The body of this post never says «ویتامین» — only its tag does.
		self.assertEqual(self._slugs('?q=ویتامین'), ['tagged-post'])

	def test_a_category_narrows_the_list(self):
		self.assertEqual(self._slugs('?category=nutrition'), ['nutrition-post'])

	def test_a_tag_narrows_the_list(self):
		self.assertEqual(self._slugs('?tag=vitamin'), ['tagged-post'])

	def test_search_and_category_combine(self):
		self.assertEqual(
			self._slugs('?q=تغذیه&category=nutrition'),
			['nutrition-post'],
		)
		self.assertEqual(self._slugs('?q=مکمل&category=nutrition'), [])

	def test_an_unknown_category_renders_the_empty_state_not_a_404(self):
		response = self.client.get(reverse('blog:list') + '?category=nope')

		self.assertEqual(response.status_code, 200)
		self.assertEqual(list(response.context['posts']), [])
		self.assertContains(response, 'مطلبی با این فیلتر پیدا نشد')

	def test_an_unknown_tag_renders_the_empty_state_not_a_404(self):
		response = self.client.get(reverse('blog:list') + '?tag=nope')

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'مطلبی با این فیلتر پیدا نشد')

	def test_an_inactive_category_is_not_offered_as_a_chip(self):
		make_category(slug='hidden', name='پنهان', is_active=False)

		response = self.client.get(reverse('blog:list'))

		slugs = [category.slug for category in response.context['categories']]
		self.assertIn('nutrition', slugs)
		self.assertNotIn('hidden', slugs)

	def test_only_tags_of_published_posts_are_offered(self):
		hidden = make_post(title='پنهان', slug='hidden-post', is_published=False)
		hidden.tags.add(make_tag(name='پنهان', slug='hidden-tag'))

		response = self.client.get(reverse('blog:list'))

		slugs = [tag.slug for tag in response.context['tags']]
		self.assertIn('vitamin', slugs)
		self.assertNotIn('hidden-tag', slugs)

	def test_the_unfiltered_empty_state_differs_from_the_filtered_one(self):
		Post.objects.all().delete()

		response = self.client.get(reverse('blog:list'))

		self.assertContains(response, 'هنوز مطلبی منتشر نشده است')


class SeoTests(TestCase):
	def test_the_title_prefers_the_seo_title(self):
		post = make_post(
			slug='seo-post',
			title='عنوان معمولی',
			meta_title='عنوان SEO سفارشی',
		)

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertContains(
			response,
			'<title>عنوان SEO سفارشی | وبلاگ تاتامی پلاس</title>',
		)

	def test_the_title_falls_back_to_the_post_title(self):
		post = make_post(slug='plain-post', title='عنوان معمولی')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertContains(
			response,
			'<title>عنوان معمولی | وبلاگ تاتامی پلاس</title>',
		)

	def test_the_description_prefers_the_seo_description(self):
		post = make_post(
			slug='desc-post',
			excerpt='خلاصهٔ معمولی',
			meta_description='توضیح SEO سفارشی',
		)

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertContains(
			response,
			'<meta name="description" content="توضیح SEO سفارشی">',
		)

	def test_a_post_written_before_seo_existed_falls_back_to_its_excerpt(self):
		post = make_post(slug='legacy-post', excerpt='خلاصهٔ قدیمی')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertContains(
			response,
			'<meta name="description" content="خلاصهٔ قدیمی">',
		)

	def test_a_post_with_no_seo_data_gets_no_empty_description_tag(self):
		post = make_post(slug='bare-post')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertNotContains(response, '<meta name="description" content="">')

	def test_the_detail_page_declares_a_canonical_url_and_open_graph(self):
		post = make_post(slug='og-post', title='مطلب OG')

		response = self.client.get(reverse('blog:detail', args=[post.slug]))

		self.assertContains(response, 'rel="canonical"')
		self.assertContains(response, '<meta property="og:type" content="article">')
		self.assertContains(response, '<meta property="og:title"')

	def test_the_list_page_has_a_meta_description(self):
		response = self.client.get(reverse('blog:list'))

		self.assertContains(response, '<meta name="description"')
		self.assertContains(response, 'rel="canonical"')


class PostReferenceTests(TestCase):
	def setUp(self):
		self.post = make_post(slug='with-links', title='مطلب دارای پیوند')

	def _reference(self, app_label, model, **fields):
		target = make_target(app_label, model, **fields)
		reference = PostReference.objects.create(
			post=self.post,
			content_type=ContentType.objects.get_for_model(target),
			object_id=target.pk,
		)
		return reference, target

	def test_a_published_quiz_is_linked_with_its_own_url(self):
		_, target = self._reference(
			'quiz',
			'quiz',
			title='آزمون تغذیه',
			slug='nutrition-quiz',
			status='published',
		)

		response = self.client.get(reverse('blog:detail', args=[self.post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, reverse('quiz:detail', args=[target.slug]))
		self.assertContains(response, 'آزمون تغذیه')

	def test_an_unpublished_quiz_is_dropped_from_the_page(self):
		_, target = self._reference(
			'quiz',
			'quiz',
			title='آزمون پنهان',
			slug='hidden-quiz',
			status='draft',
		)

		response = self.client.get(reverse('blog:detail', args=[self.post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, reverse('quiz:detail', args=[target.slug]))
		self.assertNotContains(response, 'آزمون پنهان')

	def test_an_active_provider_is_linked_by_id(self):
		_, target = self._reference(
			'providers',
			'provider',
			name='کلینیک تغذیه',
			specialty='تغذیه',
			phone='09120000000',
		)

		response = self.client.get(reverse('blog:detail', args=[self.post.slug]))

		self.assertContains(response, reverse('providers:detail', args=[target.pk]))
		self.assertContains(response, 'کلینیک تغذیه')

	def test_an_inactive_provider_is_dropped_from_the_page(self):
		_, target = self._reference(
			'providers',
			'provider',
			name='کلینیک بسته',
			specialty='تغذیه',
			phone='09120000001',
			is_active=False,
		)

		response = self.client.get(reverse('blog:detail', args=[self.post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, 'کلینیک بسته')
		self.assertNotContains(response, 'مرتبط با این مطلب')

	def test_a_deleted_target_leaves_the_page_working(self):
		_, target = self._reference(
			'quiz',
			'quiz',
			title='آزمون حذف‌شده',
			slug='gone-quiz',
			status='published',
		)
		target.delete()

		response = self.client.get(reverse('blog:detail', args=[self.post.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, 'مرتبط با این مطلب')

	def test_a_hidden_target_resolves_to_nothing(self):
		reference, _ = self._reference(
			'quiz',
			'quiz',
			title='آزمون مخفی',
			slug='shy-quiz',
			status='draft',
		)

		self.assertIsNone(reference.resolve())
		self.assertIsNone(reference.get_absolute_url())

	def test_a_visible_target_resolves_to_its_public_url(self):
		reference, target = self._reference(
			'quiz',
			'quiz',
			title='آزمون آشکار',
			slug='open-quiz',
			status='published',
		)

		self.assertIsNotNone(reference.resolve())
		self.assertEqual(
			reference.get_absolute_url(),
			reverse('quiz:detail', args=[target.slug]),
		)


class BlogTaxonomyModelTests(TestCase):
	def test_deleting_a_category_keeps_its_posts(self):
		category = make_category()
		post = make_post(slug='orphan-post', category=category)

		category.delete()

		post.refresh_from_db()
		self.assertIsNone(post.category)

	def test_category_and_tag_slugs_may_contain_persian_letters(self):
		category = make_category(slug='تغذیه')
		tag = make_tag(name='ویتامین', slug='ویتامین')

		self.assertEqual(
			self.client.get(
				reverse('blog:list') + '?category=تغذیه',
			).status_code,
			200,
		)
		self.assertEqual(
			self.client.get(reverse('blog:list') + '?tag=ویتامین').status_code,
			200,
		)
		self.assertEqual(str(category), 'تغذیه')
		self.assertEqual(str(tag), 'ویتامین')


class BlogAdminTaxonomyTests(TestCase):
	def setUp(self):
		self.staff = get_user_model().objects.create_superuser(
			phone='09120000171',
		)
		self.client.force_login(self.staff)

	def test_category_add_derives_a_unicode_slug(self):
		response = self.client.post(
			reverse('admin:blog_blogcategory_add'),
			{
				'name': 'تغذیه',
				'slug': '',
				'is_active': 'on',
				'sort_order': '0',
			},
		)

		self.assertRedirects(response, reverse('admin:blog_blogcategory_changelist'))
		category = BlogCategory.objects.get()
		self.assertEqual(category.slug, slugify('تغذیه', allow_unicode=True))

	def test_tag_add_derives_a_unicode_slug(self):
		response = self.client.post(
			reverse('admin:blog_blogtag_add'),
			{'name': 'ویتامین', 'slug': ''},
		)

		self.assertRedirects(response, reverse('admin:blog_blogtag_changelist'))
		tag = BlogTag.objects.get()
		self.assertEqual(tag.slug, slugify('ویتامین', allow_unicode=True))

	def test_post_add_saves_the_category_tags_and_seo_fields(self):
		category = make_category()
		tag = make_tag()

		response = self.client.post(
			reverse('admin:blog_post_add'),
			{
				'title': 'مطلب تازه',
				'slug': '',
				'category': str(category.pk),
				'tags': [str(tag.pk)],
				'excerpt': '',
				'meta_title': 'عنوان SEO',
				'meta_description': 'توضیح SEO',
				'body': 'متن مطلب',
				'author': '',
				'is_published': 'on',
				'published_at': '',
				'references-TOTAL_FORMS': '0',
				'references-INITIAL_FORMS': '0',
				'references-MIN_NUM_FORMS': '0',
				'references-MAX_NUM_FORMS': '1000',
			},
		)

		self.assertRedirects(response, reverse('admin:blog_post_changelist'))
		post = Post.objects.get()
		self.assertEqual(post.category, category)
		self.assertEqual(list(post.tags.all()), [tag])
		self.assertEqual(post.meta_title, 'عنوان SEO')
		self.assertEqual(post.meta_description, 'توضیح SEO')

	def test_the_change_form_carries_the_reference_inline(self):
		post = make_post(slug='inline-post')

		response = self.client.get(reverse('admin:blog_post_change', args=[post.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'references-0-content_type')
		self.assertContains(response, 'references-0-object_id')

	def test_the_reference_inline_only_offers_linkable_types(self):
		post = make_post(slug='inline-types')

		response = self.client.get(reverse('admin:blog_post_change', args=[post.pk]))

		self.assertContains(
			response,
			str(ContentType.objects.get(app_label='providers', model='provider')),
		)
		self.assertNotContains(
			response,
			str(ContentType.objects.get(app_label='accounts', model='user')),
		)

	def test_the_publish_column_is_editable_from_the_list(self):
		self.assertEqual(PostAdmin.list_editable, ('is_published',))

		make_post(slug='draft-post', is_published=False)
		response = self.client.get(reverse('admin:blog_post_changelist'))

		self.assertEqual(response.status_code, 200)
		# The editable column is a formset row, so the input carries the
		# `form-0-` prefix rather than the bare field name.
		self.assertContains(response, 'name="form-0-is_published"')
