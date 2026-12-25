from django.db import migrations, models


def remove_recheck_permission(apps, schema_editor):
    apps.get_model("auth", "Permission").objects.filter(
        content_type__app_label="content", codename="verify_liveclassbooking"
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0060_live_class_zoom_link_sent"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="liveclassbooking",
            name="liveclass_paystack_transaction_unique",
        ),
        migrations.AlterModelOptions(
            name="liveclassbooking",
            options={"ordering": ["-created_at"]},
        ),
        migrations.RunPython(remove_recheck_permission, migrations.RunPython.noop),
        # The two columns stay in the database, unused: the previous website version still
        # reads them while a release is under way or if it has to be put back.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(model_name="liveclassbooking", name="paystack_checkout_url"),
                migrations.RemoveField(model_name="liveclassbooking", name="paystack_mode"),
            ],
        ),
        migrations.AlterField(
            model_name="liveclassbooking",
            name="payment_provider",
            field=models.CharField(
                choices=[("payfast", "PayFast")], db_default="payfast", default="payfast", max_length=12
            ),
        ),
        migrations.AlterField(
            model_name="payment",
            name="provider",
            field=models.CharField(choices=[("payfast", "PayFast")], max_length=16),
        ),
        migrations.AddField(
            model_name="paymentwebhookevent",
            name="alerted_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
