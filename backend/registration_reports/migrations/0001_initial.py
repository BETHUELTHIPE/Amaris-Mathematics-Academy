from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

def private_tables(apps,schema_editor):
    if schema_editor.connection.vendor!="postgresql": return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")
        roles=[schema_editor.quote_name(row[0]) for row in cursor.fetchall()]
    for name in ("MarketingPermission","RegistrationReport"):
        table=schema_editor.quote_name(apps.get_model("registration_reports",name)._meta.db_table)
        schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
        if roles: schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {', '.join(roles)}")

class Migration(migrations.Migration):
    initial=True
    dependencies=[migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name="MarketingPermission",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("account_id",models.UUIDField(db_index=True)),
            ("channel",models.CharField(choices=[("email","Email"),("phone","Telephone")],max_length=5)),
            ("granted",models.BooleanField(default=False)),
            ("adult_verified",models.BooleanField(default=False)),
            ("contact_digest",models.CharField(blank=True,max_length=64)),
            ("evidence_reference",models.CharField(max_length=200)),
            ("recorded_at",models.DateTimeField(auto_now_add=True)),
            ("recorded_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL))
        ],options={"ordering":["-recorded_at","-pk"]}),
        migrations.CreateModel(name="RegistrationReport",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("kind",models.CharField(choices=[("weekly","Friday report"),("monthly","Monthly archive")],max_length=7)),
            ("period_start",models.DateField()),
            ("period_end",models.DateField(help_text="Exclusive period boundary, South African local date.")),
            ("created_at",models.DateTimeField(auto_now_add=True)),
            ("summary",models.JSONField(default=dict)),
            ("cohort_ids",models.JSONField(default=list,editable=False)),
            ("delivery_status",models.CharField(choices=[("not_due","Archive only"),("pending","Ready to send"),("sending","Sending / uncertain"),("sent","SMTP accepted"),("uncertain","Review required")],default="not_due",max_length=12)),
            ("smtp_accepted_at",models.DateTimeField(blank=True,null=True)),
            ("recipient",models.EmailField(blank=True,max_length=254))
        ],options={"ordering":["-period_end","kind"],"constraints":[models.UniqueConstraint(fields=("kind","period_start","period_end"),name="unique_registration_report_period")]}),
        migrations.RunPython(private_tables,migrations.RunPython.noop)
    ]
