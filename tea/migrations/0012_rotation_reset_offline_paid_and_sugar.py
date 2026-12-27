from django.db import migrations, models
from django.db.models import F


def backfill_without_sugar_qty(apps, schema_editor):
    VoteItem = apps.get_model("tea", "VoteItem")
    VoteItem.objects.filter(sugar_option="without").update(without_sugar_qty=F("quantity"))


class Migration(migrations.Migration):

    dependencies = [
        ("tea", "0011_alter_voteitem_sugar_option"),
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
        migrations.RunPython(backfill_without_sugar_qty, migrations.RunPython.noop),
    ]
