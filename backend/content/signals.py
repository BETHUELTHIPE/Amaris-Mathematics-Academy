from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .public_cache import rotate_generation

from .models import (
    FAQ,
    Announcement,
    AnnouncementMedia,
    Course,
    CourseCategory,
    CourseModule,
    Lesson,
    NavigationItem,
    Page,
    PageSection,
    PricingPlan,
    SiteSettings,
    Testimonial,
)

PUBLIC_CONTENT_MODELS = (
    SiteSettings,
    NavigationItem,
    Page,
    PageSection,
    CourseCategory,
    Course,
    CourseModule,
    Lesson,
    PricingPlan,
    Testimonial,
    FAQ,
    Announcement,
    AnnouncementMedia,
)


@receiver(post_save, sender=None, dispatch_uid="content.invalidate_public_cache_on_save")
@receiver(post_delete, sender=None, dispatch_uid="content.invalidate_public_cache_on_delete")
def invalidate_public_cache(sender, using, **_kwargs):
    if sender in PUBLIC_CONTENT_MODELS:
        transaction.on_commit(rotate_generation, using=using, robust=True)
