"""Create demo data so the site can be clicked through by hand.

Idempotent: every row is keyed on a stable slug or phone number, so running
the command twice changes nothing. None of this is required by the code —
the catalog is normally entered through Django Admin, and this command only
gives stage-4 manual/browser QC something to look at on a fresh database.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from club.models import Course, Episode
from coaches.models import CoachPortfolio
from providers.models import Provider, ServiceCategory
from quiz.models import Choice, Question, Quiz, QuizCategory
from store.models import Category, Product, ProductVariant

# Not a playable video; it only exists so the private-stream and download
# paths have a real file behind them during QC.
FAKE_VIDEO = b'\x00\x00\x00\x18ftypmp42seed-lesson'


class Command(BaseCommand):
	help = 'Seed demo shop, coach, course, quiz and provider rows for manual QC. Safe to re-run.'

	def handle(self, *args, **options):
		self.seed_shop()
		profile = self.seed_accounts()
		self.seed_course(profile)
		self.seed_quiz()
		self.seed_provider()
		self.stdout.write(self.style.SUCCESS('Demo data is in place; running this again changes nothing.'))
		self.stdout.write('Student login phone: 09120000099 (the OTP is printed to the runserver console).')
		self.stdout.write('Coach login phone:   09120000098.')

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
		"""A student to log in with, plus the published coach the course needs."""
		user_model = get_user_model()
		user_model.objects.get_or_create(
			phone='09120000099',
			defaults={'username': 'seed-student', 'is_profile_complete': True},
		)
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
		return profile

	def seed_course(self, profile):
		if profile is None or not profile.pk:
			return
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

	def seed_provider(self):
		category, _ = ServiceCategory.objects.get_or_create(
			slug='seed-physio',
			defaults={'name': 'فیزیوتراپی'},
		)
		Provider.objects.get_or_create(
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
