#!/usr/bin/env bash
# Build the ARM64 images for a release, test them on a throwaway database, and publish them. Deploys nothing.
# Used by the "AWS release" workflow: release_images.sh build|test|publish
# Needs SITE_ADDRESS, REPOSITORY (the registry address of the images) and OLD_BACKEND (the running digest).
set -euo pipefail
old="$REPOSITORY@$OLD_BACKEND"

case "$1" in
build)
  docker build -q --label "amaris.source=$GITHUB_SHA" -t release:backend backend & backend=$!
  docker build -q --build-arg "NEXT_PUBLIC_SITE_URL=$SITE_ADDRESS" --label "amaris.source=$GITHUB_SHA" \
    -t release:frontend -f deploy/aws/frontend.Dockerfile frontend & frontend=$!
  docker pull -q "$old" >/dev/null
  wait "$backend"; wait "$frontend"
  for part in backend frontend; do
    test "$(docker image inspect --format '{{.Architecture}}' "release:$part")" = arm64
  done
  ;;
test)
  docker network create --internal release >/dev/null
  docker run -d --name release-db --network release -e POSTGRES_DB=qa -e POSTGRES_USER=qa \
    -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17-alpine >/dev/null
  for _ in {1..30}; do docker exec release-db pg_isready -q -U qa -d qa -h 127.0.0.1 && break; sleep 1; done
  settings=(--network release -e DATABASE_URL=postgresql://qa@release-db:5432/qa -e DATABASE_SSL_REQUIRED=false
    -e SUPABASE_DATABASE_REQUIRED=false -e DJANGO_DEBUG=true -e DJANGO_SECRET_KEY=disposable-check-only
    -e DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS=0 -e EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend
    -e DJANGO_ALLOWED_HOSTS=127.0.0.1 -e ALLOWED_HOSTS=127.0.0.1)
  django() { local image=$1; shift; docker run --rm "${settings[@]}" --entrypoint python "$image" manage.py "$@"; }

  # The running version must keep working on the upgraded database: both run together for some minutes,
  # and going back must stay possible.
  django "$old" migrate --noinput --verbosity 0
  django release:backend migrate --noinput --verbosity 1
  django release:backend makemigrations --check --dry-run
  django "$old" shell -c '
import uuid
from django.apps import apps
from django.db import router
from content.models import ContactEnquiry, StudentRecord
for model in apps.get_models():
    if model._meta.managed and router.allow_migrate_model("default", model):
        list(model._default_manager.using("default").all()[:1])
StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="a@example.test", first_name="Go", last_name="Back")
ContactEnquiry.objects.create(name="a", email="a@example.test", subject="s", message="m")'
  django release:backend shell -c '
from content.models import ContactEnquiry, StudentRecord
assert StudentRecord.objects.count() == ContactEnquiry.objects.count() == 1'
  echo "The running version works on the upgraded database"

  answers() {  # container, command that prints the status
    local name=$1 code=0; shift
    for _ in {1..40}; do
      code=$(docker exec "$name" "$@" 2>/dev/null || true)
      [[ "$code" == 200 ]] && { echo "$name starts"; return 0; }
      sleep 2
    done
    docker logs "$name" 2>&1 | tail -30
    return 1
  }
  docker run -d --name release-backend "${settings[@]}" release:backend >/dev/null
  docker run -d --name release-frontend --network release -e "SITE_URL=$SITE_ADDRESS" release:frontend >/dev/null
  answers release-backend python -c \
    'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8000/health/live/", timeout=3).status)'
  answers release-frontend node -e \
    'fetch("http://127.0.0.1:3000/login").then((reply) => console.log(reply.status))'
  docker rm -f release-backend release-frontend release-db >/dev/null
  docker network rm release >/dev/null
  ;;
publish)
  for part in backend frontend; do
    tag="release-$part-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
    docker tag "release:$part" "$REPOSITORY:$tag"
    docker push -q "$REPOSITORY:$tag" >/dev/null
    digest=$(aws ecr describe-images --repository-name "${REPOSITORY#*/}" --image-ids "imageTag=$tag" \
      --query 'imageDetails[0].imageDigest' --output text)
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
    echo "PUBLISHED $part $digest"
    echo "$part=$digest" >> "$GITHUB_OUTPUT"
  done
  ;;
*) echo "Use build, test or publish" >&2; exit 2 ;;
esac
