from django.contrib import admin
from django.urls import reverse
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links

from .models import Cart, CartItem, Category, Product, ProductImage, ProductVariant


class ProductVariantInline(admin.TabularInline):
	model = ProductVariant
	extra = 1


class ProductImageInline(admin.TabularInline):
	model = ProductImage
	extra = 1


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
	list_display = ('name', 'slug', 'is_active')
	list_filter = ('is_active',)
	search_fields = ('name',)
	prepopulated_fields = {'slug': ('name',)}


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
	list_display = ('name', 'category', 'training_level', 'is_active')
	list_filter = ('is_active', 'category', 'training_level')
	search_fields = ('name', 'description', 'variants__sku')
	list_select_related = ('category',)
	prepopulated_fields = {'slug': ('name',)}
	inlines = (ProductVariantInline, ProductImageInline)


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
	list_display = ('sku', 'product', 'size', 'color', 'price', 'stock_quantity', 'is_active')
	list_filter = ('is_active', 'size', 'color')
	search_fields = ('sku', 'product__name')
	list_select_related = ('product',)
	autocomplete_fields = ('product',)


class CartItemInline(admin.TabularInline):
	model = CartItem
	readonly_fields = ('variant', 'quantity')
	extra = 0


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
	list_display = ('id', 'user', 'session_key', 'updated_at')
	list_filter = (('updated_at', JDateFieldListFilter),)
	search_fields = ('user__phone', 'session_key')
	list_select_related = ('user',)
	readonly_fields = ('user', 'session_key', 'created_at', 'updated_at')
	inlines = (CartItemInline,)


@register_links
def _cart_relations(user):
	return [{
		'label': 'سبد خرید',
		'count': Cart.objects.filter(user=user).count(),
		'url': reverse('admin:store_cart_changelist') + f'?q={user.phone}',
	}]
