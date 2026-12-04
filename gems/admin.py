from uuid import uuid4

from django import forms
from django.contrib import admin
from django.urls import reverse
from django_jalali.admin.filters import JDateFieldListFilter

from accounts.admin_links import register as register_links

from .models import GemReason, GemRule, GemTransaction
from .services import InsufficientGems, balance_of, recalculate


@admin.register(GemRule)
class GemRuleAdmin(admin.ModelAdmin):
	list_display = ('reason', 'amount', 'is_percentage', 'daily_limit', 'is_active')
	list_editable = ('amount', 'is_percentage', 'daily_limit', 'is_active')
	list_filter = ('is_active', 'is_percentage')
	search_fields = ('reason',)


@admin.register(GemTransaction)
class GemTransactionAdmin(admin.ModelAdmin):
	"""The ledger is append-only: the only write here is a reasoned adjustment.

	A correction never edits a stored row — it appends a new `manual` row whose
	`note` holds the «دلیل» (why) and whose `created_by` records who typed it.
	Row + `note` + `created_by` together are the «سابقه» (audit trail).

	`can_adjust_gems` (a `Meta.permissions` codename) is chosen over
	superuser-only because a support/finance staff member must be able to fix a
	balance without also getting change/delete on the ledger, and the codename
	can be handed out per group.
	"""

	# Only these four inputs ever reach the form; `ref_type`, `ref_id`,
	# `created_by` and `created_at` are stamped server-side in `save_model`.
	fields = ('user', 'amount', 'reason', 'note')
	list_display = ('user', 'amount', 'reason', 'note', 'created_by', 'ref_type', 'ref_id', 'created_at')
	list_filter = ('reason', 'created_by', ('created_at', JDateFieldListFilter))
	search_fields = ('user__phone', 'ref_id', 'note')
	list_select_related = ('user', 'created_by')
	autocomplete_fields = ('user',)
	# Rows are not clickable: every link would open the change view, which is
	# read-only by design — the columns carry the whole history.
	list_display_links = ()

	def get_readonly_fields(self, request, obj=None):
		# The change form is view-only (change permission is denied below), so
		# everything stays readonly there; the add form opens exactly the four
		# adjustment inputs.
		if obj is None:
			return ()
		return ('user', 'amount', 'reason', 'note')

	def has_view_permission(self, request, obj=None):
		# An adjuster must be able to read the history they just appended to,
		# even without `view_gemtransaction`/`change_gemtransaction`.
		return request.user.has_perm('gems.can_adjust_gems') or super().has_view_permission(request, obj)

	def has_add_permission(self, request):
		# The ledger is append-only from the service layer; the one hand-written
		# row allowed is an adjustment, gated by its own codename.
		return request.user.has_perm('gems.can_adjust_gems')

	def has_change_permission(self, request, obj=None):
		# Stored rows are never edited — a correction is a new row, so the
		# change view stays closed for everyone, superusers included.
		return False

	def has_delete_permission(self, request, obj=None):
		# The ledger must survive intact: `recalculate()` and every audit read
		# it, so deleting a row would silently rewrite history.
		return False

	def formfield_for_choice_field(self, db_field, request, **kwargs):
		if db_field.name == 'reason':
			# An adjustment may only carry the manual reason: any other choice
			# would impersonate an automatic event and collide with its unique
			# (user, reason, ref) key.
			kwargs['choices'] = [(GemReason.MANUAL, GemReason.MANUAL.label)]
		return super().formfield_for_choice_field(db_field, request, **kwargs)

	def get_form(self, request, obj=None, **kwargs):
		form_class = super().get_form(request, obj, **kwargs)
		# `required=False` so an empty note always trips the Persian message in
		# `clean()` below rather than Django's generic "required" error. (The
		# field is absent on the read-only change form.)
		if 'note' in form_class.base_fields:
			form_class.base_fields['note'].required = False

		class AdjustmentForm(form_class):
			def clean(self):
				cleaned = super().clean()

				# Guarded so the read-only change form (all fields readonly,
				# `note` absent) does not raise on a missing key.
				if 'note' in self.fields:
					note = str(cleaned.get('note') or '').strip()
					if not note:
						# Without the «دلیل» the row would not be auditable.
						raise forms.ValidationError({'note': ['برای اصلاح دستی، ثبت دلیل (توضیح) الزامی است.']})
					cleaned['note'] = note

				amount = cleaned.get('amount')
				user = cleaned.get('user')
				if amount == 0:
					# The model's CheckConstraint forbids a zero row; say it in
					# Persian instead of letting the insert blow up.
					raise forms.ValidationError({'amount': ['مقدار اصلاح نمی‌تواند صفر باشد.']})
				if amount is not None and amount < 0 and user is not None:
					# A debit may never push the balance below zero — the same
					# refusal as `services.spend()`: `gem_balance` is a
					# PositiveIntegerField, so a negative Sum could never be
					# cached and the invariant would break everywhere.
					if balance_of(user) + amount < 0:
						raise forms.ValidationError({
							'amount': [str(InsufficientGems('جم کافی نیست؛ نمی‌توان موجودی کاربر را منفی کرد.'))],
						})
				return cleaned

		return AdjustmentForm

	def save_model(self, request, obj, form, change):
		# `change` is always False (`has_change_permission` denies it), so this
		# only ever appends a brand-new adjustment row.
		obj.reason = GemReason.MANUAL
		obj.created_by = request.user
		# Unique event key: two corrections for the same user must not collide
		# on (user, reason, ref_type, ref_id).
		obj.ref_type = 'adjustment'
		obj.ref_id = uuid4().hex
		super().save_model(request, obj, form, change)
		# Repairs the cached balance from the ledger — `gem_balance` is never
		# updated by hand, only through `recalculate()`.
		recalculate(obj.user)


@register_links
def _gem_relations(user):
	return [{
		'label': 'سابقهٔ جم‌ها',
		'count': GemTransaction.objects.filter(user=user).count(),
		'url': reverse('admin:gems_gemtransaction_changelist') + f'?q={user.phone}',
	}]
