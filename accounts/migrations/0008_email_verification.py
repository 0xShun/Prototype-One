from django.db import migrations, models
from django.utils import timezone


def mark_existing_profiles_verified(apps, schema_editor):
    StudentProfile = apps.get_model('accounts', 'StudentProfile')
    StudentProfile.objects.using(schema_editor.connection.alias).filter(
        email_verified_at__isnull=True,
    ).update(email_verified_at=timezone.now())


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0007_studentprofile_staff_access_status'),
    ]

    operations = [
        migrations.AddField(
            model_name='studentprofile',
            name='email_verified_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='studentprofile',
            name='email_verification_sent_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(mark_existing_profiles_verified, migrations.RunPython.noop),
    ]
