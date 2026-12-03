from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('persistence', '0006_message_cited_source_ids'),
    ]

    # Only a nullable column, so the previous image keeps inserting after a rollback (AD-14)
    operations = [
        migrations.AddField(
            model_name='message',
            name='page_path',
            field=models.CharField(blank=True, max_length=200, null=True),
        ),
    ]
