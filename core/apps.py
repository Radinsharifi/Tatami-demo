from django.apps import AppConfig


class CoreConfig(AppConfig):
	"""The orchestrator app: no models, only cross-cutting commands.

	Management commands that need to touch several apps live here so no
	domain app has to import one that sits above it in the dependency graph.
	"""

	name = 'core'
