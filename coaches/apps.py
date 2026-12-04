from django.apps import AppConfig


class CoachesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'coaches'
    verbose_name = 'مربیان'

    def ready(self):
        import coaches.signals  # noqa: F401  (creates the profile on approval)
        import coaches.profile_completion  # noqa: F401  (registers the completion section)
        import coaches.profile_facts  # noqa: F401  (registers the profile facts)
