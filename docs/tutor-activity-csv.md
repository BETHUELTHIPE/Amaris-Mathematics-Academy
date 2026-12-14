# Tutor activity CSV

Every newly generated weekly tutor CSV starts with NAME, SURNAME, CELL and EMAIL,
with the event fields after them. It remains ordinary UTF-8 CSV: no branding rows,
formulas, logo or styling in the data. The new file is a private, encrypted S3
artifact accessible through the existing verified-superuser report desk.
Historical XLSX artifacts and old manifests still work and are not rewritten.

Django account names and email are used for live reports only behind the existing
residency gate. A verified superuser links a cell number to the specific Tutor
account through Tutor report contacts. A missing or invalid number is blank; do
not infer one from an applicant, learner or similarly named account.
Import CELL as text to preserve leading zeroes.

The only attachment option is synthetic Stockholm staging with an explicitly
enabled test setting and reserved @example.test inbox. The attachment is read
from the private report and checked against the manifest hash before mail.
Keep real reports behind authenticated Admin links; no real contacts are sent out
by this candidate. Do not regenerate the old one-time approved SES test.
