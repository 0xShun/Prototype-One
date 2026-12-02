from django.db import migrations, models


def rename_and_assign_admin(apps, schema_editor):
    User = apps.get_model('auth', 'User')
    Profile = apps.get_model('accounts', 'StudentProfile')
    database = schema_editor.connection.alias
    old = User.objects.using(database).filter(username='counselor_demo').first()
    existing = User.objects.using(database).filter(username__iexact='counselor_admin').first()
    if existing:
        raise RuntimeError('Cannot rename counselor_demo: counselor_admin already exists.')
    if not old:
        raise RuntimeError('Cannot assign support administrator: counselor_demo does not exist.')
    profile = Profile.objects.using(database).filter(user_id=old.pk, is_counselor=True).first()
    if not profile:
        raise RuntimeError('The support administrator must have a counselor profile.')
    old.username = 'counselor_admin'
    old.save(using=database, update_fields=['username'])
    profile.is_support_admin = True
    profile.save(using=database, update_fields=['is_support_admin'])
    User.objects.using(database).filter(
        studentprofile__is_teacher=True,
        studentprofile__is_teacher_approved=False,
    ).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [('accounts', '0005_alter_usernotification_kind')]

    operations = [
        migrations.AddField(
            model_name='studentprofile',
            name='is_support_admin',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(rename_and_assign_admin),
    ]
