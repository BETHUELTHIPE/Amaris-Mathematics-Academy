# TEMPORARY: build main with PR 680 for the ARM64 staging servers, check it against the running image's database, scan, publish. Deploys nothing.
set -euo pipefail
account=110156539003; registry=$account.dkr.ecr.eu-north-1.amazonaws.com; repo=$registry/amaris-staging-frontend
old=$repo@sha256:a52538b6dd466e69250d1696c4b20a21c7028b81db38a2d926b04e25df236c91  # live before this release
test "$(aws sts get-caller-identity --query Account --output text)" = "$account"
trap 'docker logout "$registry" >/dev/null 2>&1 || true' EXIT
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
case "$1" in
build)
  docker build -q --label "amaris.source=$GITHUB_SHA" -t rel:backend backend > /tmp/b.id & b=$!
  docker build -q --build-arg NEXT_PUBLIC_SITE_URL=https://16.171.164.5 --label "amaris.source=$GITHUB_SHA" -t rel:frontend -f deploy/aws/frontend.Dockerfile frontend > /tmp/f.id & f=$!
  docker pull -q "$old" >/dev/null
  wait $b; wait $f
  for c in backend frontend; do test "$(docker image inspect --format '{{.Architecture}}' rel:$c)" = arm64; done
  ;;
check)
  docker network create --internal relnet >/dev/null
  docker run -d --name relpg --network relnet -e POSTGRES_DB=qa -e POSTGRES_USER=qa -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17-alpine >/dev/null
  for i in {1..30}; do docker exec relpg pg_isready -q -U qa -d qa -h 127.0.0.1 && break; sleep 1; done
  E=(--network relnet -e DATABASE_URL=postgresql://qa@relpg:5432/qa -e DATABASE_SSL_REQUIRED=false -e SUPABASE_DATABASE_REQUIRED=false -e DJANGO_DEBUG=true -e DJANGO_SECRET_KEY=disposable-check-only -e DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS=0 -e EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend)
  dj() { local i=$1; shift; docker run --rm "${E[@]}" --entrypoint python "$i" manage.py "$@"; }
  dj "$old" migrate --noinput --verbosity 0
  dj rel:backend migrate --noinput --verbosity 1
  dj rel:backend makemigrations --check --dry-run
  # The running image must keep reading and writing after the upgrade, so going back stays possible.
  dj "$old" shell -c 'from content.models import StudentRecord as S; from content.library_models import LibraryResource as L; import uuid; S.objects.create(supabase_user_id=uuid.uuid4(), email="back@example.test", first_name="Go", last_name="Back"); L.objects.create(title="Back", subject="Mathematics", level="Grade 10", resource_type="textbook", file="f.pdf", original_name="f.pdf", size_bytes=1, content_type="application/pdf")'
  dj rel:backend shell -c 'from content.models import StudentRecord as S; from content.library_models import LibraryResource as L; assert S.objects.get().curriculum == "" and L.objects.get().title == "Back"; print("OLD_IMAGE_WORKS_ON_NEW_SCHEMA")'
  dj rel:backend shell -c 'from content.services.registration import update_register; from content.models import StudentRecord as S; update_register(); assert S.objects.get().student_number.startswith("STU-"); print("OLD_IMAGE_STUDENTS_GET_NUMBERS")'
  # The running image must also still create a slot and booking on the upgraded database.
  dj "$old" shell -c 'from datetime import timedelta; from django.contrib.auth.models import User; from django.utils import timezone; from content.models import *; import uuid; t=User.objects.create_user("t"); n=timezone.now()+timedelta(days=2); s=TutorAvailabilitySlot.objects.create(tutor=t, programme="caps", subject="mathematics", level="Grade 10", starts_at=n, ends_at=n+timedelta(hours=1), zoom_join_url="https://zoom.example.test/1"); LiveClassBooking.objects.create(reference="r", idempotency_key="kkkkkkkk", student=StudentRecord.objects.get(), slot=s, programme="caps", subject="mathematics", level="Grade 10", topic="x"); print("OLD_IMAGE_STILL_BOOKS")'
  # And still record a PayFast notification and a paid course.
  dj "$old" shell -c 'from content.payment_models import PaymentWebhookEvent as E; from content.models import *; E.objects.create(provider="payfast", provider_reference="1", payment_status="COMPLETE", local_reference="r", payload_hash="h"); LiveClassBooking.objects.filter(reference="r").update(status="confirmed")'
  dj rel:backend shell -c 'from content.payment_models import PaymentWebhookEvent as E; from content.models import *; assert E.objects.get().alerted_at is None and LiveClassBooking.objects.get().payment_provider == "payfast"; print("OLD_IMAGE_STILL_RECORDS_PAYMENTS")'
  # Enquiries and paid video requests are the two tables this release changes.
  dj "$old" shell -c 'from content.models import *; import uuid; ContactEnquiry.objects.create(name="a", email="a@example.test", subject="s", message="m"); VideoRequest.objects.create(reference="v", idempotency_key="vvvvvvvv", student=StudentRecord.objects.get(), programme="caps", subject="mathematics", level="Grade 10", topic="x", request_type=VideoRequest.RequestType.values[0], amount=1)'
  dj rel:backend shell -c 'from content.models import *; assert ContactEnquiry.objects.get().ai_reply_status == "not_queued" and VideoRequest.objects.get().uploaded_video is None; print("OLD_IMAGE_STILL_SAVES_ENQUIRIES_AND_REQUESTS")'
  docker run -d --name relweb "${E[@]}" -e ALLOWED_HOSTS=127.0.0.1 -e DJANGO_ALLOWED_HOSTS=127.0.0.1 rel:backend >/dev/null
  code=0
  for i in {1..40}; do code=$(docker exec relweb python -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8000/health/live/", timeout=3).status)' 2>/dev/null || true); [[ "$code" == 200 ]] && break; sleep 2; done
  [[ "$code" == 200 ]] || { docker logs relweb 2>&1 | tail -30; exit 1; }
  echo "BACKEND_STARTS"
  docker run --rm --network none --entrypoint node --mount "type=bind,source=$PWD/deploy/tmp-staging-release/response-policy.mjs,target=/app/policy.mjs,readonly" rel:frontend /app/policy.mjs
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Open answer book or addendum" /app' && echo PAST_PAPERS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Large uploads are temporarily unavailable" /app' && echo LARGE_UPLOADS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Upload recording" /app' && echo CLASS_RECORDINGS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Requested lesson: " /app && ! grep -rqF "Completed YouTube or direct videos" /app' && echo REQUESTED_VIDEOS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Show more courses" /app' && echo ALL_COURSES_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Monthly financial reports" /app' && echo TUTOR_REPORTS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Join Zoom class" /app && grep -rqF "Change the Zoom link" /app' && echo ZOOM_LINKS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "All lessons in this course" /app' && echo COURSE_LESSONS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Pay for your video" /app && ! grep -rqi paystack /app/.output && test -f /app/.output/public/motion.js' && echo PAYFAST_ONLY_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Your orders need attention" /app && grep -rqF "Your payment was refunded." /app' && echo PAYMENT_ALERTS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Student number" /app/.output && grep -rqF "Tutor number: " /app/.output' && echo NUMBERS_IN_BUILD
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Complete your registration" /app/.output && grep -rqF "Private learner" /app/.output' && echo REQUIRED_DETAILS_IN_BUILD
  dj rel:backend shell -c 'from content.authentication import registration_complete as r; assert not r({"user_metadata": {"full_name": "A Google"}}); print("REQUIRED_DETAILS_IN_BACKEND")'
  docker run --rm --network none --entrypoint sh rel:frontend -c 'grep -rqF "Yes, send me the reports" /app/.output && grep -rqF "I am the parent or guardian of" /app/.output' && echo PARENT_PAGE_IN_BUILD
  dj rel:backend shell -c 'from content.authentication import registration_complete as r; from content.services.parent_contacts import parent_details_complete as p; assert not p({"is_adult": False}, "s@example.test") and p({"is_adult": True}, "s@example.test"); print("PARENT_RULE_IN_BACKEND")'
  docker run --rm --network none --entrypoint sh rel:frontend -c 'test -f /app/.output/public/student-presence.js && grep -rqF "Activity while you are signed in" /app/.output' && echo STUDENT_PAGES_IN_BUILD
  docker rm -f relweb relpg >/dev/null; docker network rm relnet >/dev/null
  ;;
push)
  for c in backend frontend; do
    tag="pr680-$c-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
    docker tag "rel:$c" "$repo:$tag"; docker push -q "$repo:$tag" >/dev/null
    digest="$(aws ecr describe-images --repository-name amaris-staging-frontend --image-ids "imageTag=$tag" --query 'imageDetails[0].imageDigest' --output text)"
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
    echo "PUBLISHED $c $digest $tag"
    echo "$c=$digest" >> "$GITHUB_OUTPUT"
  done
  ;;
esac
