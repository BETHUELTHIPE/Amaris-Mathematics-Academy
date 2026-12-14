"""A narrow email attachment builder. Live records never qualify for this staging fixture."""
import hashlib
from email.message import EmailMessage

FILENAME = "Tutor_Activities_Stockholm_Staging.csv"
SHA256 = "ad561813dab3af3c88518bade94d335ca78c215b2f9abf2790a5d2f56af376c1"
SUBJECT = "[STAGING] Tutor activities CSV backed up to S3"
BODY = (
    "The tutor activities CSV was saved to private AWS S3 in Stockholm. "
    "The attached CSV is an exact copy and contains seven synthetic activity records. "
    "No live tutor data is included."
)


def compose_verified_fixture(archived_bytes, sender, superuser):
    if not (sender.endswith("@example.test") and superuser.endswith("@example.test")):
        raise ValueError("The automated staging fixture permits test mailboxes only")
    if hashlib.sha256(archived_bytes).hexdigest() != SHA256:
        raise ValueError("Attachment does not match the isolated tutor fixture")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = superuser
    message["Subject"] = SUBJECT
    message.set_content(BODY)
    message.add_attachment(archived_bytes, maintype="text", subtype="csv", filename=FILENAME)
    return message
