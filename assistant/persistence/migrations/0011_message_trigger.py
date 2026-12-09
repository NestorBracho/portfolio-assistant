from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('persistence', '0010_page_events'),
    ]

    operations = [
        migrations.AddField(
            model_name='message',
            name='trigger',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
