from django.apps import AppConfig


class GemsConfig(AppConfig):
	default_auto_field = 'django.db.models.BigAutoField'
	name = 'gems'
	verbose_name = 'جم‌ها'

	def ready(self):
		import gems.receivers  # noqa: F401  (registers the award receivers)
