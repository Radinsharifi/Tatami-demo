from calendar import timegm
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import requests
from django.utils.html import strip_tags
from django.utils.text import Truncator

from .models import NewsItem

MAX_FEED_BYTES = 2 * 1024 * 1024


def fetch_feed(url):
    with requests.get(
        url,
        headers={'User-Agent': 'TatamiPlus/1.0'},
        timeout=(5, 10),
        stream=True,
        allow_redirects=False,
    ) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError(f'Unexpected HTTP status {response.status_code}')
        data = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            data.extend(chunk)
            if len(data) > MAX_FEED_BYTES:
                raise ValueError('Feed exceeds the size limit')
    return bytes(data)


def item_url(feed_url, link):
    if not link:
        return ''
    try:
        parts = urlsplit(urljoin(feed_url, link))
        if parts.scheme in ('http', 'https') and parts.hostname and not parts.username and not parts.password:
            return urlunsplit(parts._replace(fragment=''))
    except ValueError:
        pass
    return ''


def plain_text(value, length):
    cleaned = ' '.join(strip_tags(unescape(value)).split())
    return Truncator(cleaned).chars(length)


def import_feed(source):
    feed = feedparser.parse(fetch_feed(source.url), sanitize_html=True, resolve_relative_uris=False)
    if not feed.version or (feed.bozo and not feed.entries):
        raise ValueError('Invalid RSS or Atom feed')

    items = {}
    for entry in feed.entries:
        url = item_url(source.url, entry.get('link'))
        title = plain_text(entry.get('title', ''), 300)
        if not title or not url or len(url) > 2048:
            continue
        timestamp = entry.get('published_parsed') or entry.get('updated_parsed')
        published_at = datetime.fromtimestamp(timegm(timestamp), timezone.utc) if timestamp else None
        key = sha256(url.encode()).hexdigest()
        items.setdefault(key, NewsItem(
            url_key=key,
            title=title,
            url=url,
            summary=plain_text(entry.get('summary', ''), 240),
            source=source.name,
            region=source.region,
            published_at=published_at,
        ))

    NewsItem.objects.bulk_create(
        items.values(),
        update_conflicts=True,
        unique_fields=['url_key'],
        update_fields=['title', 'summary', 'published_at'],
    )
    return len(items)
