from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('captacao', '0021_ia_retomada'),
    ]

    operations = [
        migrations.AddField(
            model_name='whatsappmensagem',
            name='transcricao',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='whatsappmensagem',
            name='transcricao_tentativas',
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
