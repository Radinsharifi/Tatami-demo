from django.contrib.syndication.views import Feed
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.utils.html import escape
from django.views.decorators.http import require_safe

from .models import NewsItem

PAGE_SIZE = 20


def visible_news(region):
    items = NewsItem.objects.filter(is_visible=True)
    if region:
        items = items.filter(region=region)
    return items


@require_safe
def news_list(request):
    region = request.GET.get('region', '')
    if region and region not in NewsItem.Region.values:
        return JsonResponse({'error': 'region must be iran or world'}, status=400)
    paginator = Paginator(visible_news(region), PAGE_SIZE)
    try:
        page = paginator.page(request.GET.get('page', 1))
    except PageNotAnInteger:
        return JsonResponse({'error': 'page must be an integer'}, status=400)
    except EmptyPage:
        raise Http404('News page not found')
    return JsonResponse({
        'count': paginator.count,
        'page': page.number,
        'has_next': page.has_next(),
        'results': list(page.object_list.values(
            'id', 'title', 'url', 'summary', 'source', 'region', 'published_at',
        )),
    })


class JudoNewsFeed(Feed):
    title = 'اخبار جودو ایران و جهان | تاتامی پلاس'
    description = 'تازه‌ترین اخبار جودو از منابع ایران و جهان'

    def get_object(self, request):
        region = request.GET.get('region', '')
        if region and region not in NewsItem.Region.values:
            raise Http404('News region not found')
        return region

    def link(self, region):
        url = reverse('judo_news:list')
        return f'{url}?region={region}' if region else url

    def items(self, region):
        return visible_news(region)[:PAGE_SIZE]

    def item_title(self, item):
        return item.title

    def item_link(self, item):
        return item.url

    def item_description(self, item):
        return escape(item.summary)

    def item_author_name(self, item):
        return item.source

    def item_pubdate(self, item):
        return item.published_at
