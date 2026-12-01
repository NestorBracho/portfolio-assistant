from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('persistence', '0004_message_index_version'),
    ]

    # Only nullable columns, so the previous image keeps inserting after a rollback (AD-14)
    operations = [
        migrations.AddField(
            model_name='message',
            name='knowledge_degraded',
            field=models.BooleanField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='message',
            name='knowledge_degraded_kind',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
