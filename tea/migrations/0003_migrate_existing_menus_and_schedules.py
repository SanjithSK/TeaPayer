from django.db import migrations


def migrate_existing_data(apps, schema_editor):
    Group = apps.get_model("tea", "Group")
    Item = apps.get_model("tea", "Item")
    PollSchedule = apps.get_model("tea", "PollSchedule")
    Poll = apps.get_model("tea", "Poll")

    # 1. Ensure existing items belong to their shop's group
    for item in Item.objects.select_related("shop").all():
        if item.group_id is None and item.shop_id and item.shop.group_id is not None:
            item.group_id = item.shop.group_id
            item.save(update_fields=["group_id"])

    # 2. Ensure every existing group has at least one default PollSchedule
    for group in Group.objects.all():
        schedule = PollSchedule.objects.filter(group=group).first()
        if not schedule:
            schedule = PollSchedule.objects.create(
                group=group,
                name="Daily tea",
                active=True,
                weekdays=group.active_weekdays,
                open_time=group.poll_open_time,
                close_time=group.poll_close_time,
                reminder_minutes=10,
                default_shop=group.default_shop,
            )
        Poll.objects.filter(group=group, schedule__isnull=True).update(schedule=schedule)


class Migration(migrations.Migration):
    dependencies = [
        ("tea", "0002_alter_poll_options_and_more"),
    ]

    operations = [
        migrations.RunPython(migrate_existing_data, migrations.RunPython.noop),
    ]
