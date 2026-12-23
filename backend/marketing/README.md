# Marketing drafts (Django Admin)

1. Apply the Django migrations in the target environment through the usual release workflow.
2. Sign in as a Django superuser and open **Marketing drafts → Campaign briefs**.
3. Enter a brief and choose **Save and continue editing**. The second section shows the
   announcement, SMS/WhatsApp text, word/character counts, missing details, and the
   optional 50-second vertical storyboard. An incomplete brief can be saved.
4. Verify the source facts and the registration destination, then use the list action
   **Mark selected briefs reviewed**. Missing details and copy-length violations block review.
   Changing the brief removes its reviewed status.

The workspace assembles copy from staff-approved inputs. It does not call an AI provider
or infer curriculum content. For a maths example, enter only brief-approved wording and
LaTeX checked against the source material. Storyboards show text and graphics only.
No publishing or delivery, S3 uploads, recurring jobs, public APIs, or personal
information collection are added. Campaign dates are advisory.

A fictional campaign is included as an **optional** fixture
(`python manage.py loaddata example_marketing_draft` in a fresh local demo database);
it is not auto-imported at deployment. Run `python manage.py test marketing` for the tests.
