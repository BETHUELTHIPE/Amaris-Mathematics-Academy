from django.db import migrations, models


def forward(apps, schema_editor):
    alias = schema_editor.connection.alias
    institution = apps.get_model("school_portal", "Institution").objects.using(alias)
    institution.filter(exam_body="IEB").update(sector="INDEPENDENT")
    institution.filter(exam_body="TVET").update(sector="TVET")
    institution.filter(exam_body="CET").update(sector="CET")
    for name in ("Institution", "GradeLevel", "Pricing"):
        apps.get_model("school_portal", name).objects.using(alias).filter(exam_body="TVET").update(exam_body="NCV")


def reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in ("Institution", "GradeLevel", "Pricing"):
        apps.get_model("school_portal", name).objects.using(alias).filter(exam_body="NCV").update(exam_body="TVET")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0005_protect_learner_invites_and_seats")]
    operations = [
        migrations.RenameModel("School", "Institution"),
        migrations.RemoveConstraint("Institution", "schools_valid_type"),
        migrations.RemoveConstraint("GradeLevel", "grade_unique_school_type_code"),
        migrations.RemoveConstraint("GradeLevel", "grade_unique_school_type_label"),
        migrations.RenameField("Institution", "school_type", "exam_body"),
        migrations.RenameField("Institution", "emis", "identifier"),
        migrations.RenameField("GradeLevel", "school_type", "exam_body"),
        migrations.RenameField("Pricing", "school_type", "exam_body"),
        migrations.AddField("Institution", "sector", models.CharField(max_length=11, default="PUBLIC")),
        migrations.RunPython(forward, reverse),
    ]
