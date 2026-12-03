from django.apps import AppConfig


class GymsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'gyms'
    verbose_name = 'مدیریت باشگاه‌ها'

    def ready(self):
        import gyms.profile_completion  # noqa: F401  (registers the completion section)
        import gyms.profile_facts  # noqa: F401  (registers the profile facts)
