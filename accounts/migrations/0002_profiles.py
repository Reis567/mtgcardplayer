from django.db import migrations, models
from django.utils.text import slugify
import accounts.models


def fill_slugs(apps, schema_editor):
    PlayerProfile = apps.get_model('accounts', 'PlayerProfile')
    used = set()
    for profile in PlayerProfile.objects.order_by('created_at'):
        base = slugify(profile.nickname) or 'jogador'
        slug, number = base, 2
        while slug in used:
            slug = f'{base}-{number}'
            number += 1
        used.add(slug)
        profile.slug = slug
        profile.save(update_fields=['slug'])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='playerprofile',
            options={'ordering': ['-is_preset', 'nickname']},
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='slug',
            field=models.SlugField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='photo',
            field=models.ImageField(blank=True, null=True, upload_to='profiles/'),
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='is_preset',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='active',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='lifecounter_id',
            field=models.PositiveIntegerField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='playerprofile',
            name='lifecounter_photo',
            field=models.URLField(blank=True, default=''),
        ),
        migrations.AlterField(
            model_name='playerprofile',
            name='avatar_color',
            field=models.CharField(default='#c9a24b', max_length=7),
        ),
        migrations.AlterField(
            model_name='playerprofile',
            name='session_key',
            field=models.CharField(db_index=True, default=accounts.models._legacy_session_key, max_length=40, unique=True),
        ),
        migrations.RunPython(fill_slugs, migrations.RunPython.noop),
    ]
