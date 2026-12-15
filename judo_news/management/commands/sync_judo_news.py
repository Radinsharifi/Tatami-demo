import requests
from django.core.management.base import BaseCommand, CommandError

from judo_news.importer import import_feed
from judo_news.models import NewsItem
from judo_news.sources import SOURCES


class Command(BaseCommand):
    help = 'Import judo news from the configured RSS sources.'

    def add_arguments(self, parser):
        parser.add_argument('--region', choices=NewsItem.Region.values)

    def handle(self, *args, **options):
        failures = []
        for source in SOURCES:
            if options['region'] and options['region'] != source.region:
                continue
            try:
                count = import_feed(source)
            except (requests.RequestException, ValueError) as error:
                failures.append(source.name)
                self.stderr.write(f'{source.name}: {error}')
            else:
                self.stdout.write(f'{source.name}: {count} items synced')
        if failures:
            raise CommandError('Failed feeds: ' + ', '.join(failures))
