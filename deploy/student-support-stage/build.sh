#!/usr/bin/env bash
set -euo pipefail
component=${1:?backend or frontend}
release=c7e859e52f9cba659ff5c2507236ce41959f0bb4
frontend_base=15ce75308c2d498c795ac8f2fe7733c694a76163
backend_base=8a50d06aa59ddc9b2a3363770a3e9906e9d3a416
export AWS_PAGER=
account=110156539003
registry=$account.dkr.ecr.eu-north-1.amazonaws.com
repo=amaris-staging-frontend
images=$registry/$repo
test "$(aws sts get-caller-identity --query Account --output text)" = "$account"
live=$(aws ecs describe-services --cluster amaris-ecs-staging --services amaris-web-staging-stateless --query 'services[0].taskDefinition' --output text)
test "${live##*/}" = amaris-staging-admin-native-monitoring-full-candidate:7
base=$(aws ecs describe-task-definition --task-definition "$live" | jq -er --arg c "$component" '.taskDefinition.containerDefinitions[] | select(.name == $c) | .image')
scratch=$(mktemp -d)
cleanup() {
    docker rm -f "support-$component-qa" support-db >/dev/null 2>&1 || true
    docker network rm support-qa >/dev/null 2>&1 || true
    docker logout "$registry" >/dev/null 2>&1 || true
    rm -rf "$scratch"
}
trap cleanup EXIT
if [[ "$component" == backend ]]; then
    expected=sha256:64295c4c8be7ccb37f334d092cadbf1caf248091ea7e82cfb1b99954c5eadfdf
else
    test "$component" = frontend
    expected=sha256:a290f913d7a6e10533085cf0ee27cae1d03c851d2398518fb0b313198fde62f6
fi
test "$base" = "$images@$expected"
git cat-file -e "$release^{commit}"
git cat-file -e "$frontend_base^{commit}"
git cat-file -e "$backend_base^{commit}"
if [[ "$component" == backend ]]; then
    aws ecr get-login-password | docker login --username AWS --password-stdin "$registry"
    docker pull "$base"
    git archive "$release" backend/student_support | tar -x -C "$scratch"
    git show "$release:backend/content/services/assistant.py" > "$scratch/assistant.py"
    git show "$backend_base:backend/content/services/assistant.py" > "$scratch/assistant-baseline.py"
    cp deploy/student-support-stage/package.py "$scratch/package.py"
    cat > "$scratch/Dockerfile" <<'DOCKER'
ARG BASE
FROM ${BASE}
ARG RELEASE
LABEL org.opencontainers.image.amaris.student-support-source=${RELEASE}
COPY --chown=amaris:amaris backend/student_support /app/student_support
COPY --chown=amaris:amaris assistant.py assistant-baseline.py package.py /tmp/student-support-build/
RUN cmp /tmp/student-support-build/assistant-baseline.py /app/content/services/assistant.py \
    && cp /tmp/student-support-build/assistant.py /app/content/services/assistant.py \
    && python /tmp/student-support-build/package.py /tmp/student-support-build backend \
    && rm -r /tmp/student-support-build
DOCKER
    docker build --network none --build-arg BASE="$base" --build-arg RELEASE="$release" -t "support-$component:sealed" "$scratch"
    docker network create support-qa
    docker run -d --name support-db --network support-qa -e POSTGRES_USER=student_support_qa -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17-alpine
    for i in $(seq 1 40); do
        if docker exec support-db pg_isready -U student_support_qa; then break; fi
        sleep 2
    done
    docker exec support-db pg_isready -U student_support_qa
    docker run --rm --network support-qa -e DATABASE_URL=postgresql://student_support_qa@support-db:5432/student_support_qa \
        -e DJANGO_SECRET_KEY=synthetic-qa-placeholder-never-used-outside-runner \
        -e DJANGO_DEBUG=true -e DJANGO_SECURE_SSL_REDIRECT=true \
        --entrypoint python "support-$component:sealed" manage.py test student_support --verbosity 2
    docker run --rm --network none -e DJANGO_DEBUG=true --entrypoint python "support-$component:sealed" \
        manage.py makemigrations student_support --check --dry-run
else
    mkdir "$scratch/feature" "$scratch/baseline"
    git archive "$frontend_base" frontend deploy/aws/frontend.Dockerfile | tar -x -C "$scratch/baseline"
    git archive "$release" frontend/app/api/student-support frontend/app/dashboard/complaint-or-suggestion \
        frontend/components/site/student-support-chat.tsx frontend/components/site/student-support-referral.tsx \
        frontend/lib/auth.ts frontend/lib/private-upstream.ts | tar -x -C "$scratch/feature"
    python deploy/student-support-stage/package.py "$scratch/feature/frontend" "$scratch/baseline/frontend"
    docker build --build-arg NEXT_PUBLIC_SITE_URL=https://16.171.164.5 \
        --label "org.opencontainers.image.revision=$frontend_base" \
        --label "org.opencontainers.image.amaris.student-support-source=$release" \
        -t "support-$component:sealed" -f "$scratch/baseline/deploy/aws/frontend.Dockerfile" "$scratch/baseline/frontend"
    docker run -d --name support-frontend-qa -p 127.0.0.1:3400:3000 "support-$component:sealed"
    for i in $(seq 1 40); do
        if curl --silent --fail http://127.0.0.1:3400/login >/dev/null; then break; fi
        sleep 2
    done
    python - <<'PY'
import re
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
client = build_opener(NoRedirect())
base = "http://127.0.0.1:3400"
for path, allowed in [
    ("/login", (200,)),
    ("/api/student-support", (401,)),
    ("/dashboard/complaint-or-suggestion", (200, 302, 303, 307, 308)),
]:
    try:
        response = client.open(base + path, timeout=8)
    except HTTPError as error:
        response = error
    assert response.code in allowed, (path, response.code, allowed)
    if path.startswith("/dashboard/"):
        if response.code == 200:
            body = response.read(1024 * 1024).decode(errors="replace")
            assert re.search(r"(?:NEXT_REDIRECT|http-equiv=.refresh.).{0,150}/login", body, re.IGNORECASE)
        else:
            assert "/login" in response.headers["Location"]
    if response.code == 401:
        assert "no-store" in response.headers["Cache-Control"]
PY
fi
docker inspect --format '{{.Architecture}}' "support-$component:sealed" | grep -Fx arm64
