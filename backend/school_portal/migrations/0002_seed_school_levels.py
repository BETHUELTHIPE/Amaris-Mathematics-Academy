from decimal import Decimal

from django.db import migrations


def seed(apps, schema_editor):
    Grade = apps.get_model("school_portal", "GradeLevel")
    Pricing = apps.get_model("school_portal", "Pricing")
    alias = schema_editor.connection.alias
    grades = {
        "CAPS": [("R", "Grade R")] + [(str(n), f"Grade {n}") for n in range(1, 13)],
        "IEB": [("R", "Grade R")] + [(str(n), f"Grade {n}") for n in range(1, 13)],
        "TVET": [(f"NCV{n}", f"NCV Level {n}") for n in range(2, 5)],
        "CET": [("CET-G12", "CET Grade 12"), ("CET-L4", "CET Level 4")],
    }
    for school_type, levels in grades.items():
        for order, (code, label) in enumerate(levels):
            Grade.objects.using(alias).get_or_create(school_type=school_type, code=code,
                                                    defaults={"label": label, "sort_order": order})
        Pricing.objects.using(alias).get_or_create(school_type=school_type,
                                                  defaults={"monthly_per_learner": Decimal("450.00"), "months": 12})


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
