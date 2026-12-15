from django.urls import path

from .views import JudoNewsFeed, news_list

app_name = 'judo_news'

urlpatterns = [
    path('api/', news_list, name='list'),
    path('rss.xml', JudoNewsFeed(), name='rss'),
]
