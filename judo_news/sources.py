from dataclasses import dataclass

from .models import NewsItem


@dataclass(frozen=True)
class FeedSource:
    name: str
    url: str
    region: NewsItem.Region


SOURCES = (
    FeedSource('خبرگزاری مهر', 'https://www.mehrnews.com/rss?kw=%D8%AC%D9%88%D8%AF%D9%88', NewsItem.Region.IRAN),
    FeedSource('JudoInside', 'https://judoinside.com/site/rss', NewsItem.Region.WORLD),
    FeedSource('British Judo', 'https://www.britishjudo.org.uk/feed/', NewsItem.Region.WORLD),
)
