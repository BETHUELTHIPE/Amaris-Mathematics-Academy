"""Private staging probe run within the exact Assistant backend container."""

import http.client
import os
from uuid import uuid4

import django
from django.db import connections, transaction
from django.test import override_settings


def check_http(port, path, status, *, origin=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        headers = {"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}
        if origin:
            headers.update({"Origin": origin, "Content-Type": "application/json"})
        connection.request(
            "POST" if origin else "GET",
            path,
            body=b"{}" if origin else None,
            headers=headers,
        )
        response = connection.getresponse()
        assert response.status == status, (port, path, response.status)
        if path == "/api/assistant":
            assert "no-store" in response.getheader("Cache-Control", "")
        response.read(250000)
    finally:
        connection.close()


def check_history():
    from assistant_history.database import RUNTIME_ALIAS, RUNTIME_ROLE, SCHEMA
    from assistant_history.models import AssistantProfile
    from content.assistant_views import (
        CONSENT_VERSION,
        AmarisAssistantOnboardingView,
        AmarisAssistantView,
        AssistantIdentity,
    )
    from rest_framework.test import APIRequestFactory, force_authenticate

    db = connections[RUNTIME_ALIAS]
    db.ensure_connection()
    assert db.connection.pgconn.ssl_in_use
    owner = AssistantIdentity(uuid4(), "assistant-release-check@example.invalid")
    visitor = AssistantIdentity(uuid4(), "assistant-release-visitor@example.invalid")
    factory = APIRequestFactory()
    assistant = AmarisAssistantView.as_view()
    onboard = AmarisAssistantOnboardingView.as_view()

    def run(view, method, identity, body=None):
        make = getattr(factory, method)
        req = make("/api/v1/assistant/", body, format="json") if body is not None else make("/api/v1/assistant/")
        force_authenticate(req, user=identity)
        response = view(req)
        assert "no-store" in response["Cache-Control"]
        return response

    assert AssistantProfile.objects.db == RUNTIME_ALIAS
    with transaction.atomic(using=RUNTIME_ALIAS), override_settings(OPENAI_API_KEY=""):
        with db.cursor() as cursor:
            cursor.execute(
                "SELECT current_schema(), current_user, "
                "has_schema_privilege(current_user, current_schema(), 'CREATE'), "
                "has_table_privilege(current_user, 'amaris_assistant.django_migrations', 'SELECT')"
            )
            assert cursor.fetchone() == (SCHEMA, RUNTIME_ROLE, False, False)
        assert run(assistant, "get", owner).data["ready"] is False
        applied = run(
            onboard, "post", owner,
            {
                "first_name": "Synthetic",
                "surname": "Learner",
                "email": owner.email,
                "south_african": True,
                "province": "Gauteng",
                "accept_terms": True,
                "accept_disclaimer": True,
                "consent_version": CONSENT_VERSION,
            },
        )
        assert applied.status_code == 200
        question = {"message": "How can I register, choose courses and book lessons?", "request_id": str(uuid4())}
        reply = run(assistant, "post", owner, question)
        assert reply.status_code == 200
        assert run(assistant, "post", owner, question).data == reply.data
        assert run(assistant, "get", owner).data["turns"] == [reply.data["turn"]]
        assert run(assistant, "get", visitor).data["turns"] == []
        transaction.set_rollback(True, using=RUNTIME_ALIAS)
    assert not AssistantProfile.objects.filter(owner_id=owner.pk).exists()


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    django.setup()
    check_http(8000, "/health/ready/", 200)
    check_http(8080, "/login", 200)
    check_http(3000, "/ai-guide", 200)
    check_http(3000, "/api/assistant", 401)
    check_http(8080, "/api/assistant", 401, origin="https://16.171.164.5")
    check_http(8080, "/api/assistant", 403, origin="https://unrelated.example")
    check_history()
    print("PASS_ASSISTANT_TLS_AND_PRIVATE_ROLLBACK_SAFE_HISTORY")


if __name__ == "__main__":
    main()
