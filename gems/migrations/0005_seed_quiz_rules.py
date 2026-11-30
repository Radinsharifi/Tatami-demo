from django.db import migrations


# Starting values, not business constants: every one of these is edited from
# Django Admin afterwards. The daily caps are in gems, not attempts — the
# same unit `episode_complete` uses — so a retake loop cannot run the ledger
# up unbounded while the team decides what a quiz is worth.
DEFAULT_RULES = [
    # (reason, amount, is_percentage, daily_limit)
    ('quiz_complete', 5, False, 50),
    ('quiz_pass', 10, False, 50),
]


def seed_rules(apps, schema_editor):
    GemRule = apps.get_model('gems', 'GemRule')
    for reason, amount, is_percentage, daily_limit in DEFAULT_RULES:
        GemRule.objects.get_or_create(
            reason=reason,
            defaults={
                'amount': amount,
                'is_percentage': is_percentage,
                'daily_limit': daily_limit,
                'is_active': True,
            },
        )


def unseed_rules(apps, schema_editor):
    GemRule = apps.get_model('gems', 'GemRule')
    GemRule.objects.filter(reason__in=[rule[0] for rule in DEFAULT_RULES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('gems', '0004_seed_invite_rules'),
        ('quiz', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_rules, unseed_rules),
    ]
