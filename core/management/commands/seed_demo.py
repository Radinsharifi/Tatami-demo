"""Create demo data so the site can be clicked through by hand.

Idempotent: every row is keyed on a stable slug, phone number, SKU, order
number or idempotency key, so running the command twice changes nothing.
None of this is required by the code — the catalog is normally entered
through Django Admin, and this command only gives manual/browser QC
something to look at on a fresh database.

Every installed app gets at least one row, including the ones whose only
surface is the admin (orders, gems, blog, gyms, provider requests), so the
pending-work dashboard on the admin index comes up populated too.

Nothing here is written behind the services' back: totals are computed from
the variant rows in this process, gems only ever move through
`gems.services.award`, and links that have a service (`coaches.invites`,
`gyms.services`) are created through it rather than by hand.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db.models import F
from django.utils import timezone

from accounts.models import StudentProfile
from blog.models import BlogCategory, BlogTag, Post, PostReference
from club.models import Course, Episode, EpisodeCompletion, Enrollment
from coaches.invites import ensure_personal_invite, redeem
from coaches.models import CoachPortfolio, CoachStudent
from gems.models import GemReason
from gems.services import award as award_gems
from gyms.models import Gym, GymStudent
from gyms.services import ensure_working_hours
from orders.models import Address, Order, OrderItem, Payment
from providers.models import Provider, ServiceCategory, ServiceRequest
from quiz.models import Choice, Question, Quiz, QuizCategory, QuizAttempt
from store.models import Cart, CartItem, Category, Product, ProductVariant

# Not a playable video; it only exists so the private-stream and download
# paths have a real file behind them during QC.
FAKE_VIDEO = b'\x00\x00\x00\x18ftypmp42seed-lesson'

# `Order.number`, `Payment.authority` and `ServiceRequest.idempotency_key` are
# the only uniqueness guarantees on those models, so they are what a re-run
# keys on. They are seed-only identifiers and are never sent to a gateway.
PAID_ORDER_NUMBER = 'TP-SEEDPAID0001'
PENDING_ORDER_NUMBER = 'TP-SEEDPEND0001'
PAID_AUTHORITY = 'SEED-ORDER-PAID-0001'
PENDING_AUTHORITY = 'SEED-ORDER-PENDING-0001'
COURSE_AUTHORITY = 'SEED-COURSE-0001'
SERVICE_REQUEST_KEY = uuid.UUID('11111111-1111-1111-1111-111111111111')

# One address, copied onto both orders exactly as checkout does it: an order
# keeps its snapshot even after the address row is edited or deleted.
ADDRESS = {
	'province': 'تهران',
	'city': 'تهران',
	'full_address': 'تهران، خیابان نمونه، کوچهٔ ۳، پلاک ۱۲، واحد ۴',
	'postal_code': '1234567890',
	'receiver_name': 'نمونهٔ گیرنده',
	'receiver_phone': '09120000099',
}


class Command(BaseCommand):
	help = 'Seed demo rows for every app: shop, orders, coaches, gym, club, quiz, gems, weblog and services. Safe to re-run.'

	def handle(self, *args, **options):
		self.seed_shop()
		student, coach, profile = self.seed_accounts()
		self.seed_gym(student)
		self.seed_pending_coach()
		course = self.seed_course(profile)
		self.seed_pending_course(profile)
		self.seed_cart(student)
		self.seed_orders(student)
		self.seed_enrollment(student, course)
		invite = self.seed_coach_link(student, profile)
		quiz = self.seed_quiz()
		self.seed_quiz_attempt(student, quiz)
		provider = self.seed_provider(student)
		self.seed_blog(coach, course, provider)

		self.stdout.write(self.style.SUCCESS('Demo data is in place; running this again changes nothing.'))
		self.stdout.write('Student login phone:  09120000099 (the OTP is printed to the runserver console).')
		self.stdout.write('Coach login phone:    09120000098 (published profile, owns the published course).')
		self.stdout.write('Coach waiting review: 09120000096 (portfolio is pending_review).')
		self.stdout.write('Gym owner login:      09120000095 (owns the seeded club).')
		if invite is not None:
			self.stdout.write(f'Coach invite code:    {invite.code} (redeem it to attach another student).')
		self.stdout.write('The admin index opens on the pending-work dashboard: every card has a row.')

	def seed_shop(self):
		category, _ = Category.objects.get_or_create(
			slug='training-wear',
			defaults={'name': 'لباس تمرین'},
		)
		products = [
			('شناژ تاتامی', 'gi-top', '180000', 8),
			('شلوار تمرین', 'training-pants', '250000', 6),
			('کمربند مشکی', 'belt', '90000', 0),
		]
		for name, slug, price, stock in products:
			product, _ = Product.objects.get_or_create(
				slug=slug,
				defaults={
					'category': category,
					'name': name,
					'description': 'محصول نمونه برای آزمون دستی مرحلهٔ چهارم.',
					'training_level': 'مبتدی',
					'is_active': True,
				},
			)
			ProductVariant.objects.get_or_create(
				sku=f'SEED-{slug}',
				defaults={
					'product': product,
					'size': 'M',
					'color': 'سفید',
					'price': Decimal(price),
					'stock_quantity': stock,
				},
			)

	def seed_accounts(self):
		"""The accounts everything else hangs off: a student and the published coach.

		Both have an unusable password on purpose — login is phone/OTP, so the
		seeded numbers are the only credential a tester needs.
		"""
		user_model = get_user_model()
		student, _ = user_model.objects.get_or_create(
			phone='09120000099',
			defaults={'username': 'seed-student', 'is_profile_complete': True},
		)
		StudentProfile.objects.get_or_create(
			user=student,
			defaults={'discipline': 'تکواندو', 'level': 'مبتدی', 'belt': 'سبز'},
		)
		# The student never ran the profile form, so the `profile_completed`
		# signal never fired; credit the same rule the receiver would.
		award_gems(student, GemReason.PROFILE_COMPLETE)

		coach, _ = user_model.objects.get_or_create(
			phone='09120000098',
			defaults={
				'username': 'seed-coach',
				'role': user_model.Role.COACH,
				'is_profile_complete': True,
			},
		)
		profile, created = CoachPortfolio.objects.get_or_create(
			user=coach,
			defaults={
				'display_name': 'مربی نمونه',
				'biography': 'مربی نمونه برای نمایش صفحهٔ عمومی در آزمون دستی.',
				'coaching_level': 'Advanced',
				'specializations': 'Taekwondo',
				'years_experience': 8,
				'certificate_details': 'مدرک فدراسیون تکواندو',
				'status': CoachPortfolio.Status.APPROVED,
				'is_published': True,
			},
		)
		if created and not profile.certificate_document:
			# Private storage: the file is only reachable through the
			# staff-only download view, never as a public URL.
			profile.certificate_document.save(
				'seed-certificate.pdf',
				ContentFile(b'%PDF-1.4 seed certificate'),
				save=True,
			)
		return student, coach, profile

	def seed_pending_coach(self):
		"""A second coach sitting in the review queue.

		Creating the account also creates its `SignupLead` (the accounts
		signal does it), so the admin's two coach cards both have a row.
		"""
		user_model = get_user_model()
		user, _ = user_model.objects.get_or_create(
			phone='09120000096',
			defaults={
				'username': 'seed-coach-pending',
				'role': user_model.Role.COACH,
				'is_profile_complete': True,
			},
		)
		profile, _ = CoachPortfolio.objects.get_or_create(
			user=user,
			defaults={
				'display_name': 'مربی در انتظار بررسی',
				'biography': 'پورتفولیویی که هنوز توسط تیم بررسی نشده است.',
				'coaching_level': 'Intermediate',
				'specializations': 'جودو',
				'years_experience': 3,
				'certificate_details': 'مدرک مربیگری جودو',
				'status': CoachPortfolio.Status.PENDING_REVIEW,
				'is_published': False,
			},
		)
		return profile

	def seed_gym(self, student):
		"""A live club with its weekly hours, and the student on its roster."""
		user_model = get_user_model()
		owner, _ = user_model.objects.get_or_create(
			phone='09120000095',
			defaults={
				'username': 'seed-gym-owner',
				'role': user_model.Role.GYM,
				'is_profile_complete': True,
			},
		)
		# Keyed on the phone number: `create_gym` always inserts, so a re-run
		# must find the row itself and only fill in what is missing.
		gym, _ = Gym.objects.get_or_create(
			phone='09120000094',
			defaults={
				'name': 'باشگاه نمونهٔ تاتامی',
				'address': 'تهران، خیابان نمونه، پلاک ۱۲',
				'owner': owner,
				'created_by': owner,
				'status': Gym.Status.ACTIVE,
				'latitude': Decimal('35.7219'),
				'longitude': Decimal('51.4114'),
			},
		)
		ensure_working_hours(gym)
		GymStudent.objects.get_or_create(gym=gym, student=student)
		return gym

	def seed_course(self, profile):
		if profile is None or not profile.pk:
			return None
		course, _ = Course.objects.get_or_create(
			slug='seed-course',
			defaults={
				'coach': profile,
				'title': 'دورهٔ نمونهٔ تاتامی',
				'description': 'دورهٔ نمونه برای آزمون دستی: قسمت اول رایگان، قسمت دوم پولی.',
				'level': Course.Level.BEGINNER,
				'price': Decimal('500000'),
				'status': Course.Status.PUBLISHED,
			},
		)
		for order, title, is_free in ((1, 'قسمت اول (رایگان)', True), (2, 'قسمت دوم', False)):
			episode, _ = Episode.objects.get_or_create(
				course=course,
				order=order,
				defaults={'title': title, 'is_free': is_free, 'duration': 150},
			)
			if not episode.video_file:
				episode.video_file.save('seed-lesson.mp4', ContentFile(FAKE_VIDEO), save=True)
		return course

	def seed_pending_course(self, profile):
		"""A course a coach has submitted, waiting for an admin to publish it."""
		if profile is None or not profile.pk:
			return None
		course, _ = Course.objects.get_or_create(
			slug='seed-course-pending',
			defaults={
				'coach': profile,
				'title': 'دورهٔ در انتظار بررسی',
				'description': 'دوره‌ای که هنوز توسط مدیر منتشر نشده است و در سایت دیده نمی‌شود.',
				'level': Course.Level.INTERMEDIATE,
				'price': Decimal('350000'),
				'status': Course.Status.PENDING_REVIEW,
			},
		)
		return course

	def seed_cart(self, student):
		"""A filled basket so checkout can be tried without shopping first."""
		cart, _ = Cart.objects.get_or_create(user=student)
		if cart.items.exists():
			return cart
		variant = ProductVariant.objects.get(sku='SEED-gi-top')
		CartItem.objects.create(cart=cart, variant=variant, quantity=1)
		return cart

	def seed_orders(self, student):
		"""One settled order, one waiting on the gateway, and an address.

		Totals are summed from the variant rows here rather than taken from a
		form, the same way checkout does it: no submitted number is trusted.
		"""
		address, _ = Address.objects.get_or_create(
			user=student,
			is_default=True,
			defaults=ADDRESS,
		)
		self.seed_paid_order(student, address)
		self.seed_pending_order(student, address)

	def seed_paid_order(self, student, address):
		variant = ProductVariant.objects.get(sku='SEED-gi-top')
		shipping = Decimal(settings.SHIPPING_FLAT_RATE)
		order, created = Order.objects.get_or_create(
			number=PAID_ORDER_NUMBER,
			defaults={
				'user': student,
				'status': Order.Status.PAID,
				'subtotal': variant.price,
				'shipping_cost': shipping,
				'total': variant.price + shipping,
				'paid_at': timezone.now(),
				**ADDRESS,
			},
		)
		payment, _ = Payment.objects.get_or_create(
			authority=PAID_AUTHORITY,
			defaults={
				'user': student,
				'amount': order.total,
				'status': Payment.Status.SUCCEEDED,
				'gateway': 'seed',
				'ref_id': 'SEEDREFPAID0001',
				'metadata': {'order_id': order.pk},
				'verified_at': timezone.now(),
			},
		)
		self.link_order_payment(order, payment)
		if not created:
			return order

		OrderItem.objects.create(
			order=order,
			variant=variant,
			product_name=variant.product.name,
			size=variant.size,
			color=variant.color,
			unit_price=variant.price,
			quantity=1,
		)
		# Stock was taken when this order settled, exactly as the callback
		# would: the conditional UPDATE keeps the seeded figure truthful and,
		# because it only runs on creation, a re-run never subtracts twice.
		ProductVariant.objects.filter(pk=variant.pk, stock_quantity__gte=1).update(
			stock_quantity=F('stock_quantity') - 1,
		)
		# The `payment_succeeded` receiver would have done this; the row was
		# written directly, so the same rule is credited the same way, with
		# the same (reason, ref) key the receiver uses.
		award_gems(
			student,
			GemReason.PURCHASE,
			ref_type='order',
			ref_id=str(order.pk),
			base_amount=payment.amount,
		)
		return order

	def seed_pending_order(self, student, address):
		"""An order parked at the gateway, for the admin's two pending cards.

		Different cart lines from the seeded basket and an empty
		`redirect_url`, so `open_order_payment` never mistakes it for the
		shopper's own unfinished checkout and resumes it by accident.
		"""
		variant = ProductVariant.objects.get(sku='SEED-training-pants')
		shipping = Decimal(settings.SHIPPING_FLAT_RATE)
		order, created = Order.objects.get_or_create(
			number=PENDING_ORDER_NUMBER,
			defaults={
				'user': student,
				'status': Order.Status.PENDING_PAYMENT,
				'subtotal': variant.price,
				'shipping_cost': shipping,
				'total': variant.price + shipping,
				**ADDRESS,
			},
		)
		payment, _ = Payment.objects.get_or_create(
			authority=PENDING_AUTHORITY,
			defaults={
				'user': student,
				'amount': order.total,
				'status': Payment.Status.PENDING,
				'gateway': 'seed',
				'metadata': {'order_id': order.pk},
			},
		)
		self.link_order_payment(order, payment)
		if created:
			OrderItem.objects.create(
				order=order,
				variant=variant,
				product_name=variant.product.name,
				size=variant.size,
				color=variant.color,
				unit_price=variant.price,
				quantity=1,
			)
		return order

	@staticmethod
	def link_order_payment(order, payment):
		"""Attach the transaction once; the field is a one-to-one."""
		if order.payment_id is None:
			order.payment = payment
			order.save(update_fields=['payment'])

	def seed_enrollment(self, student, course):
		"""The student has bought the course, so the paid episode is unlocked.

		`last_episode` points at the finished free one, which is what the
		resume pointer looks like after a student stops halfway.
		"""
		if course is None or not course.pk:
			return None
		payment, _ = Payment.objects.get_or_create(
			authority=COURSE_AUTHORITY,
			defaults={
				'user': student,
				'amount': course.price,
				'status': Payment.Status.SUCCEEDED,
				'gateway': 'seed',
				'ref_id': 'SEEDREFCOURSE0001',
				'metadata': {'course_id': course.pk},
				'verified_at': timezone.now(),
			},
		)
		first_episode = course.episodes.filter(order=1).first()
		enrollment, _ = Enrollment.objects.get_or_create(
			user=student,
			course=course,
			defaults={'payment': payment, 'last_episode': first_episode},
		)
		if first_episode is not None:
			EpisodeCompletion.objects.get_or_create(user=student, episode=first_episode)
			# Same key the `episode_completed` receiver writes, so a later
			# real completion of this episode cannot pay a second time.
			award_gems(student, GemReason.EPISODE_COMPLETE, ref=first_episode)
		return enrollment

	def seed_coach_link(self, student, profile):
		"""Attach the student to the coach through a real invite code.

		`redeem` is the only way a link is ever made, so the seeded row has
		its use count, its gem awards and its uniqueness exactly as a
		hand-typed code would.
		"""
		if profile is None or not profile.pk:
			return None
		invite = ensure_personal_invite(profile)
		if not CoachStudent.objects.filter(coach=profile, student=student).exists():
			redeem(invite.code, student)
		return invite

	def seed_quiz(self):
		category, _ = QuizCategory.objects.get_or_create(
			slug='seed-nutrition',
			defaults={'name': 'تغذیه', 'is_active': True},
		)
		quiz, created = Quiz.objects.get_or_create(
			slug='seed-quiz',
			defaults={
				'title': 'آزمون نمونهٔ تغذیه',
				'description': 'چند پرسش کوتاه برای نمایش جریان آزمون در آزمون دستی.',
				'pass_score': 60,
				'status': Quiz.Status.PUBLISHED,
				'category': category,
			},
		)
		if created or not Question.objects.filter(quiz=quiz).exists():
			questions = [
				'بهترین زمان غذا پس از تمرین چیست؟',
				'پروتئین موردنیاز روزانه چقدر است؟',
				'نوشیدن آب کافی در روز چند لیتر است؟',
			]
			for order, text in enumerate(questions, start=1):
				question = Question.objects.create(quiz=quiz, text=text, order=order)
				Choice.objects.create(question=question, text='گزینهٔ درست', is_correct=True, order=1)
				Choice.objects.create(question=question, text='گزینهٔ غلط', is_correct=False, order=2)
		return quiz

	def seed_quiz_attempt(self, student, quiz):
		"""One finished, passing run, so the results page has something to show.

		The same grading rule as `quiz.services`: blanks count as wrong and
		`score = int(correct * 100 / total + 0.5)`.
		"""
		if quiz is None or not quiz.pk:
			return None
		attempt = (
			QuizAttempt.objects
			.filter(quiz=quiz, user=student, status=QuizAttempt.Status.COMPLETED)
			.order_by('pk')
			.first()
		)
		if attempt is not None:
			return attempt

		questions = list(quiz.questions.order_by('order', 'pk'))
		if not questions:
			return None
		answers = {}
		correct = 0
		for question in questions[:2]:
			choice = question.choices.filter(is_correct=True).order_by('pk').first()
			if choice is None:
				continue
			answers[str(question.pk)] = str(choice.pk)
			correct += 1
		total = len(questions)
		attempt = QuizAttempt.objects.create(
			quiz=quiz,
			user=student,
			status=QuizAttempt.Status.COMPLETED,
			question_ids=[question.pk for question in questions],
			answers=answers,
			correct_count=correct,
			total=total,
			score=int(correct * 100 / total + 0.5),
			completed_at=timezone.now(),
		)
		# Both quiz rules, credited the way `attempt_completed` does it, then
		# snapshotted so the result page shows the real number.
		credited = 0
		entry = award_gems(student, GemReason.QUIZ_COMPLETE, ref=attempt)
		if entry is not None:
			credited += entry.amount
		if attempt.passed:
			entry = award_gems(student, GemReason.QUIZ_PASS, ref=attempt)
			if entry is not None:
				credited += entry.amount
		if credited:
			QuizAttempt.objects.filter(pk=attempt.pk).update(gems_earned=credited)
		return attempt

	def seed_provider(self, student):
		category, _ = ServiceCategory.objects.get_or_create(
			slug='seed-physio',
			defaults={'name': 'فیزیوتراپی'},
		)
		provider, _ = Provider.objects.get_or_create(
			name='دکتر نمونه',
			defaults={
				'category': category,
				'specialty': 'فیزیوتراپی و توانبخشی',
				'short_description': 'مرکز نمونه برای آزمون دستی بخش خدمات تخصصی.',
				'phone': '09120000097',
				'address': 'تهران، خیابان نمونه',
				'is_active': True,
			},
		)
		# Keyed on the idempotency key the request view would have written:
		# `notified` stays False, because nothing was actually sent to the
		# provider's phone by a seed run.
		ServiceRequest.objects.get_or_create(
			idempotency_key=SERVICE_REQUEST_KEY,
			defaults={
				'provider': provider,
				'requester': student,
				'phone': '09120000099',
				'message': 'درخواست نمونه برای آزمون دستی بخش خدمات تخصصی.',
				'status': ServiceRequest.Status.NEW,
				'notified': False,
			},
		)
		return provider

	def seed_blog(self, author, course, provider):
		"""A published post with cross-links, plus one draft.

		The references go through `ContentType`, the same way the admin
		creates them, so no app is imported that the blog must not depend on.
		"""
		category, _ = BlogCategory.objects.get_or_create(
			slug='seed-training',
			defaults={'name': 'تمرین', 'is_active': True, 'sort_order': 1},
		)
		tag, _ = BlogTag.objects.get_or_create(
			slug='seed-beginner',
			defaults={'name': 'مبتدی'},
		)
		nutrition_tag, _ = BlogTag.objects.get_or_create(
			slug='seed-nutrition',
			defaults={'name': 'تغذیه'},
		)
		post, created = Post.objects.get_or_create(
			slug='seed-post',
			defaults={
				'title': 'چطور در ده هفتهٔ اول تمرین را شروع کنیم',
				'category': category,
				'excerpt': 'یک برنامهٔ ساده برای هفته‌های اول، از گرم کردن تا استراحت بین جلسه‌ها.',
				'meta_title': 'شروع تمرین در ده هفتهٔ اول | تاتامی پلاس',
				'meta_description': 'برنامهٔ عملی ده هفته‌ای برای شروع تمرین، مناسب هنرجویان مبتدی.',
				'body': (
					'هفتهٔ اول را با همان شدتی شروع کنید که می‌توانید ادامه دهید. '
					'سه جلسهٔ کوتاه در هفته بهتر از یک جلسهٔ طولانی و پردرد است.\n\n'
					'هر جلسه را با ده دقیقه گرم کردن شروع کنید و در ده دقیقهٔ آخر '
					'بدن را آرام کنید. اگر درد عضلانی بیش از دو روز ماند، یک جلسه را حذف کنید.'
				),
				'author': author,
				'is_published': True,
				'published_at': timezone.now(),
			},
		)
		if created or not post.tags.exists():
			post.tags.add(tag, nutrition_tag)
		for target in (course, provider):
			if target is None:
				continue
			PostReference.objects.get_or_create(
				post=post,
				content_type=ContentType.objects.get_for_model(target),
				object_id=target.pk,
			)
		Post.objects.get_or_create(
			slug='seed-post-draft',
			defaults={
				'title': 'پیش‌نویس مقالهٔ هنوز منتشرنشده',
				'excerpt': 'این مقاله فقط در پنل مدیریت دیده می‌شود.',
				'body': 'متن آزمایشی برای بررسی پنهان‌ماندن پست‌های منتشرنشده در سایت.',
				'author': author,
				'is_published': False,
			},
		)
		return post
