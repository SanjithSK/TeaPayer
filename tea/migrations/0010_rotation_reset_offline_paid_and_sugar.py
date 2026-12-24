from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("tea", "0009_remove_group_auto_close_when_all_voted_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="group",
            name="rotation_reset_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="voteitem",
            name="without_sugar_qty",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="cyclemember",
            name="paid_offline",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="cyclemember",
            name="paid_offline_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="cyclemember",
            name="paid_offline_note",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
    ]
