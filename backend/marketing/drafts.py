from dataclasses import dataclass
from datetime import timedelta

PLACEHOLDER = "[PLACEHOLDER]"
STOP = "Reply STOP to opt out."
AUDIENCE_HOOK = {
    "parents": "Where does your child get stuck?",
    "students": "Which maths topic would you practise next?",
    "both": "What maths topic feels hardest right now?",
}
REQUIRED = (
    ("campaign_date", "campaign date"),
    ("programme", "programme"),
    ("lesson_details", "what the programme includes"),
    ("lesson_schedule", "lesson days and times"),
    ("price_or_offer", "price or offer"),
    ("registration_url", "Register link"),
    ("audience", "audience"),
    ("grade", "grade"),
    ("video_cycle", "whether it is a video cycle"),
)


@dataclass(frozen=True)
class Draft:
    announcement: str
    sms: str
    storyboard: tuple
    missing: tuple
    issues: tuple
    word_count: int
    sms_length: int
    next_brief_date: object

    @property
    def reviewable(self):
        return not self.missing and not self.issues


def _value(value):
    if not value or "PLACEHOLDER" in str(value).upper():
        return PLACEHOLDER
    return str(value).strip() or PLACEHOLDER


def generate(brief):
    programme, details, schedule, price, url, grade = (
        _value(getattr(brief, key))
        for key in (
            "programme",
            "lesson_details",
            "lesson_schedule",
            "price_or_offer",
            "registration_url",
            "grade",
        )
    )
    announcement = f"{programme} ({grade})\n\n{details}\n\nLesson times: {schedule}"
    if price.casefold() != "no offer":
        announcement += f"\nPrice or offer: {price}"
    announcement += f"\n\nRegister: {url}"
    pitch = brief.short_sms_pitch.strip() or programme
    sms = f"Amaris: {pitch.rstrip('.')}. Register: {url} {STOP}"
    storyboard = ()
    if brief.video_cycle == "yes":
        hook = AUDIENCE_HOOK.get(brief.audience, PLACEHOLDER)
        offer_text = schedule if price.casefold() == "no offer" else f"{schedule}. {price}."
        narration = (
            hook,
            f"{programme}. {grade}. {details}",
            offer_text,
            "Use the Register page on the Amaris website.",
        )
        storyboard = tuple(
            zip(
                ("0–3 s", "3–24 s", "24–38 s", "38–50 s"),
                (
                    "Branded title card",
                    "Whiteboard with programme and lesson details",
                    "Schedule and price card",
                    "Register card; no people shown",
                ),
                narration,
                narration[:3] + (f"{narration[3]} {url}",),
                strict=True,
            )
        )
    missing = tuple(label for key, label in REQUIRED if _value(getattr(brief, key)) == PLACEHOLDER)
    count = len(announcement.split())
    issues = []
    if count > 120:
        issues.append("Shorten the lesson details: the announcement exceeds 120 words.")
    if len(sms) > 160:
        issues.append("Shorten the SMS pitch or use a shorter verified Register link (160 characters max).")
    if not sms.isascii():
        issues.append("Use plain English characters in the SMS pitch and Register link.")
    if "[PLACEHOLDER" in sms.upper() and "Register link" not in missing and "programme" not in missing:
        issues.append("Remove the placeholder from the SMS pitch.")
    if storyboard:
        for _, _, spoken, _ in storyboard[:3]:
            if len(spoken.split()) > 45:
                issues.append("Shorten the storyboard copy so each scene can be read at a relaxed pace.")
                break
    return Draft(
        announcement,
        sms,
        storyboard,
        missing,
        tuple(issues),
        count,
        len(sms),
        brief.campaign_date + timedelta(days=14) if brief.campaign_date else None,
    )
