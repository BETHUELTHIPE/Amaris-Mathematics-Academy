from django.db import migrations


def create_staff_groups(apps, schema_editor):
    database = schema_editor.connection.alias
    groups = apps.get_model("auth", "Group").objects.using(database)
    permissions = apps.get_model("auth", "Permission").objects.using(database)
    content_types = apps.get_model("contenttypes", "ContentType").objects.using(database)

    publisher, _ = groups.get_or_create(name="Academy Content Publishers")
    reviewer, _ = groups.get_or_create(name="Academy Booking and Billing Reviewers")

    publishing_models = (
        "Page",
        "PageSection",
        "CourseCategory",
        "Course",
        "CourseModule",
        "Lesson",
        "VideoAsset",
        "ResourceAsset",
        "Testimonial",
        "FAQ",
    )
    review_models = (
        "LiveClassBooking",
        "Payment",
        "PaymentWebhookEvent",
        "PaymentReconciliationRun",
        "Invoice",
        "NotificationOutbox",
        "VideoRequest",
    )
    for group, names, actions in (
        (publisher, publishing_models, ("view", "add", "change")),
        (reviewer, review_models, ("view",)),
    ):
        for name in names:
            model = apps.get_model("content", name)
            options = model._meta
            content_type, _ = content_types.get_or_create(app_label="content", model=options.model_name)
            for action in actions:
                permission, _ = permissions.get_or_create(
                    content_type=content_type,
                    codename=f"{action}_{options.model_name}",
                    defaults={"name": f"Can {action} {options.verbose_name_raw}"},
                )
                group.permissions.add(permission)

    booking_type = content_types.get(app_label="content", model="liveclassbooking")
    verification, _ = permissions.get_or_create(
        content_type=booking_type,
        codename="verify_liveclassbooking",
        defaults={"name": "Can recheck live class booking payment"},
    )
    reviewer.permissions.add(verification)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("content", "0022_merge_paystack_tutor_media"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="liveclassbooking",
            options={
                "ordering": ["-created_at"],
                "permissions": [("verify_liveclassbooking", "Can recheck live class booking payment")],
            },
        ),
        # Keep group membership intact if the application is rolled back.
        migrations.RunPython(create_staff_groups, reverse_code=migrations.RunPython.noop),
    ]
