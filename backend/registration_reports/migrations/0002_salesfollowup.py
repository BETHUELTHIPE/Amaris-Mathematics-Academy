from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

def protect(apps,schema_editor):
    if schema_editor.connection.vendor!="postgresql": return
    table=schema_editor.quote_name(apps.get_model("registration_reports","SalesFollowUp")._meta.db_table)
    schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')")
        roles=[schema_editor.quote_name(x[0]) for x in cursor.fetchall()]
    if roles: schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {', '.join(roles)}")

class Migration(migrations.Migration):
    dependencies=[("registration_reports","0001_initial")]
    operations=[
        migrations.CreateModel(name="SalesFollowUp",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("account_id",models.UUIDField(db_index=True)),
            ("channel",models.CharField(choices=[("email","Email"),("phone","Telephone")],max_length=5)),
            ("outcome",models.CharField(choices=[("contacted","Contacted"),("no_answer","No answer"),("interested","Interested"),("not_interested","Not interested"),("requested_info","Requested information"),("do_not_contact","Do not contact")],max_length=16)),
            ("recorded_at",models.DateTimeField(auto_now_add=True)),
            ("recorded_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL))
        ],options={"ordering":["-recorded_at","-pk"]}),
        migrations.RunPython(protect,migrations.RunPython.noop)
    ]
