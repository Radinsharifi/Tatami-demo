from django.contrib import admin

from .models import NewsItem


@admin.register(NewsItem)
class NewsItemAdmin(admin.ModelAdmin):
    list_display = ('title', 'source', 'region', 'published_at', 'is_visible')
    list_filter = ('region', 'source', 'is_visible')
    list_editable = ('is_visible',)
    search_fields = ('title', 'source')
    readonly_fields = ('title', 'url', 'summary', 'source', 'region', 'published_at', 'imported_at')

    def has_add_permission(self, request):
        return False
