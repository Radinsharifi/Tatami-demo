from django.db import models


class NewsItem(models.Model):
    class Region(models.TextChoices):
        IRAN = 'iran', 'ایران'
        WORLD = 'world', 'جهان'

    url_key = models.CharField(max_length=64, unique=True, editable=False)
    title = models.CharField('عنوان', max_length=300)
    url = models.URLField('پیوند خبر', max_length=2048)
    summary = models.CharField('خلاصه', max_length=400, blank=True)
    source = models.CharField('منبع', max_length=100)
    region = models.CharField('منطقه', max_length=5, choices=Region.choices)
    published_at = models.DateTimeField('زمان انتشار', null=True, blank=True)
    imported_at = models.DateTimeField('زمان دریافت', auto_now_add=True)
    is_visible = models.BooleanField('نمایش در سایت', default=True)

    class Meta:
        verbose_name = 'خبر جودو'
        verbose_name_plural = 'اخبار جودو'
        ordering = [models.F('published_at').desc(nulls_last=True), '-id']
        indexes = [models.Index(fields=['is_visible', 'region', '-published_at'])]

    def __str__(self):
        return self.title
