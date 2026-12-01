from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('persistence', '0005_message_knowledge_degraded'),
    ]

    # Only a nullable column, so the previous image keeps inserting after a rollback (AD-14)
    operations = [
        migrations.AddField(
            model_name='message',
            name='cited_source_ids',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
