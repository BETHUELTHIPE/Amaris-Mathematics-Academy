from django.core.management.base import BaseCommand

from content.models import School
from content.school_list import load_schools


class Command(BaseCommand):
    help = "Refresh the schools and TVET colleges after scripts/build_school_list.py made a new list."

    def handle(self, *args, **options):
        self.stdout.write(f"{load_schools(School)} schools and colleges are up to date.")
