from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("tea", "0012_rotation_reset_offline_paid_and_sugar"),
    ]

    operations = [
        migrations.AlterField(
            model_name="billline",
            name="item_name_snapshot",
            field=models.CharField(max_length=120),
        ),
        migrations.AddField(
            model_name="billline",
            name="has_unpriced_items",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="CustomOrderItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80)),
                ("quantity", models.PositiveSmallIntegerField(default=1)),
                ("unit_price", models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "member",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="custom_order_items",
                        to="tea.membership",
                    ),
                ),
                (
                    "poll",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="custom_items",
                        to="tea.poll",
                    ),
                ),
            ],
            options={
                "ordering": ["created_at", "id"],
            },
        ),
    ]
