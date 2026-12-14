from django.contrib.postgres.search import TrigramWordSimilarity
from django.db import connection, transaction
from django.db.models import Case, Exists, OuterRef, Q, When
from django.db.models.functions import Greatest

from .models import DirectoryEntry, ExamBody


def autocomplete(term):
    term = " ".join(term.split())[:100]
    if len(term) < 3:
        return []
    published = DirectoryEntry.objects.filter(
        present=True,
        official_identifier=OuterRef("official_identifier"),
        sector=OuterRef("sector"),
    ).exclude(source="MANUAL")
    rows = (
        DirectoryEntry.objects.filter(present=True)
        .select_related("parent")
        .annotate(
            official_match=Exists(published),
        )
        .exclude(source="MANUAL", official_match=True)
    )
    literal = Q(name__icontains=term) | Q(town__icontains=term) | Q(official_identifier__startswith=term.upper())
    rows = rows.annotate(
        code_rank=Case(
            When(official_identifier=term.upper(), then=2),
            When(official_identifier__startswith=term.upper(), then=1),
            default=0,
        )
    )
    if connection.vendor == "postgresql":
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace "
                    "WHERE e.extname='pg_trgm'"
                )
                extension_schema = cursor.fetchone()
                if extension_schema:
                    cursor.execute(
                        "SELECT set_config('search_path', current_setting('search_path') "
                        "|| ', ' || quote_ident(%s), true)",
                        [extension_schema[0]],
                    )
            if extension_schema:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('pg_trgm.word_similarity_threshold', '0.42', true)")
                matched = rows.annotate(
                    score=Greatest(
                        TrigramWordSimilarity(term, "name"),
                        TrigramWordSimilarity(term, "town"),
                    )
                ).filter(literal | Q(name__trigram_word_similar=term) | Q(town__trigram_word_similar=term))
                return [
                    display_result(row) for row in matched.order_by("-code_rank", "-score", "name", "source_key")[:20]
                ]
    return [display_result(row) for row in rows.filter(literal).order_by("-code_rank", "name", "source_key")[:20]]


def display_result(row):
    college = row.parent.name if row.parent_id else ""
    province = row.get_province_display()
    sector = row.get_sector_display()
    where = ", ".join(part for part in (row.name, row.town, province) if part)
    qualifier = f"TVET campus of {college}" if college else sector
    label = f"{where} ({qualifier})"
    if row.exam_body == ExamBody.IEB:
        label += " · IEB"
    if row.official_identifier:
        label += f" · {row.official_identifier}"
    return {
        "id": str(row.pk),
        "name": row.name,
        "town": row.town,
        "province": province,
        "sector": sector,
        "exam_body": row.get_exam_body_display(),
        "identifier": row.official_identifier,
        "college": college,
        "label": label,
    }
