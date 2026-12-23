"""One stage catalog for the live Django views and read-only Airflow audits."""

from dataclasses import dataclass

STUDENT = {
    "accounts": ("Profile created", "Profile active"),
    "bookings": (
        "Booking created",
        "Payment verified",
        "Class scheduled",
        "Invoice issued",
        "Confirmation sent",
        "Reminder sent",
    ),
    "course-orders": ("Checkout created", "Payment verified", "Enrollment linked"),
    "course-progress": ("Enrollment recorded", "Paid access enabled", "Lesson progress recorded", "Course completed"),
    "videos": (
        "Request created",
        "Payment verified",
        "Tutor assigned",
        "Video recorded",
        "Marked ready",
        "Playback enabled",
        "Ready notice sent",
    ),
    "academic": (
        "Academic record created",
        "Zoom attendance recorded",
        "Homework submitted",
        "Primary storage recorded",
        "Backup recorded",
    ),
    "invoices": ("Invoice issued", "PDF archived"),
    "notifications": ("Notification queued", "Send recorded"),
    "library": ("Resource recorded", "Resource published"),
}
TUTOR = {
    "live-classes": ("Tutor active", "Verified booking currently in progress", "Zoom host join recorded"),
    "availability": ("Slot recorded", "Slot open"),
    "bookings": ("Booking recorded", "Payment verified", "Class scheduled", "Class marked complete"),
    "lesson-videos": ("Video uploaded", "Publication approved", "Publication active"),
    "requested-videos": ("Tutor assigned", "Video recorded", "Marked ready", "Playback enabled"),
    "academic": ("Academic record created", "Attendance recorded", "Homework submitted", "Backup recorded"),
    "library": ("Resource uploaded", "Resource published"),
    "assignments": ("Course assignment recorded", "Assignment active"),
    "personnel": ("Personnel record created", "Tutor response recorded", "Admin review resolved"),
    "earnings": ("Earning recorded", "Eligible for payout", "Payout recorded"),
    "payouts": ("Payout record created", "Payment confirmed", "Receipt sent"),
}
CATALOG = {"student": STUDENT, "tutor": TUTOR}
STATES = ("done", "waiting", "attention", "not-applicable")
STATE_LABELS = {
    "done": "Complete",
    "waiting": "Waiting",
    "attention": "Needs attention",
    "not-applicable": "Not applicable",
}


@dataclass(frozen=True)
class Step:
    label: str
    state: str
    detail: str
    at: object = None

    @property
    def state_label(self):
        return STATE_LABELS[self.state]


def steps(role, stream, evidence):
    labels = CATALOG[role][stream]
    if len(labels) != len(evidence):
        raise ValueError("Stage definition and evidence must agree")
    return tuple(Step(label, state, detail, at) for label, (state, detail, at) in zip(labels, evidence, strict=True))


def evidence(done, detail="", at=None, *, attention=False, applicable=True):
    state = "not-applicable" if not applicable else "attention" if attention else "done" if done else "waiting"
    return state, detail, at


def add_stage_totals(sections):
    """Count only the displayed sample, excluding explicitly inapplicable stages."""
    for section in sections:
        states = [step.state for row in section["rows"] for step in row["steps"]]
        section["step_totals"] = {
            "sample": len(section["rows"]),
            "applicable": len(states) - states.count("not-applicable"),
            "done": states.count("done"),
            "attention": states.count("attention"),
        }
    return sections
