from unittest.mock import patch
from xml.etree import ElementTree

from django.test import TestCase
from django.urls import reverse

from .importer import import_feed
from .models import NewsItem
from .sources import FeedSource


class JudoNewsTests(TestCase):
    def test_import_update_preserves_visibility_and_ignores_duplicate_links(self):
        source = FeedSource('Test feed', 'https://judo.example/feed/', NewsItem.Region.IRAN)
        feed = b"""<rss version="2.0"><channel>
          <title>Judo</title><link>https://judo.example/</link><description>News</description>
          <item><title>Results</title><link>/results#top</link>
            <description><![CDATA[<p>First round</p>]]></description>
            <pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate>
          </item>
          <item><title>Duplicate</title><link>https://judo.example/results</link></item>
          <item><title>Invalid link</title><link>javascript:alert(1)</link></item>
        </channel></rss>"""
        with patch('judo_news.importer.fetch_feed', return_value=feed):
            self.assertEqual(import_feed(source), 1)

        item = NewsItem.objects.get()
        self.assertEqual(item.summary, 'First round')
        self.assertEqual(item.url, 'https://judo.example/results')
        item.is_visible = False
        item.save(update_fields=['is_visible'])

        with patch('judo_news.importer.fetch_feed', return_value=feed.replace(b'Results', b'Final results')):
            self.assertEqual(import_feed(source), 1)
        item.refresh_from_db()
        self.assertEqual(item.title, 'Final results')
        self.assertFalse(item.is_visible)

    def test_public_json_and_rss_filter_region_and_hidden_items(self):
        for key, region, visible in (
            ('iran', 'iran', True),
            ('world', 'world', True),
            ('hidden', 'iran', False),
        ):
            NewsItem.objects.create(
                url_key=key,
                title=key,
                url=f'https://judo.example/{key}',
                region=region,
                source='Publisher',
                is_visible=visible,
            )
        response = self.client.get(reverse('judo_news:list'), {'region': 'iran'})
        self.assertEqual([item['title'] for item in response.json()['results']], ['iran'])

        response = self.client.get(reverse('judo_news:rss'), {'region': 'world'})
        channel = ElementTree.fromstring(response.content).find('channel')
        self.assertEqual([item.findtext('link') for item in channel.findall('item')], [
            'https://judo.example/world',
        ])
