from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [('sleep', '0001_initial')]

    operations = [
        migrations.RenameModel('SleepPlan', 'PlanSna'),
        migrations.RenameModel('SleepRecord', 'ZapisSna'),
    ]
