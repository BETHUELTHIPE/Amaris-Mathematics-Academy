"""Small, permission-aware shortcuts built from the Admin's existing app list."""

from django import template

register = template.Library()
GROUPS = (
    (
        "Teaching & bookings",
        "Courses, bookings and requests",
        ("course", "liveclassbooking", "videorequest", "studentrecord"),
    ),
    (
        "Content & announcements",
        "Publish and maintain academy pages",
        ("announcement", "page", "lesson", "resourceasset"),
    ),
    (
        "Payments & delivery",
        "Payments, invoices and notification records",
        ("payment", "invoice", "notificationoutbox", "studentalert", "paymentreconciliationrun"),
    ),
)


@register.simple_tag
def workspace_groups(app_list):
    routes = {
        item["object_name"].lower(): item
        for app in app_list
        if app["app_label"] == "content"
        for item in app["models"]
        if item.get("admin_url")
    }
    return [
        {"title": title, "description": description, "links": [routes[k] for k in keys if k in routes]}
        for title, description, keys in GROUPS
        if any(k in routes for k in keys)
    ]
