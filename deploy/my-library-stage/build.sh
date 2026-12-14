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
test "${live##*/}" = amaris-staging-admin-native-monitoring-full-candidate:8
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
    expected=sha256:520f374e326f0a436258d8b2ce408966310490aad36a9f9bb65da8589726b1cd
else
    test "$component" = frontend
    expected=sha256:ed26fbbe92e56f97e75dbcd064605951a731ace3a34145230124c0431fcdd2e6
fi
test "$base" = "$images@$expected"
git cat-file -e "$release^{commit}"
git cat-file -e "$frontend_base^{commit}"
git cat-file -e "$backend_base^{commit}"
if [[ "$component" == backend ]]; then
    if [[ -n "${LIBRARY_RECOVERED_BACKEND_ID:-}" ]]; then
        base=amaris-library-backend-base:recovered
        recovered=$(docker image inspect --format '{{.Id}} {{.Architecture}}' "$base")
        test "$recovered" = "$LIBRARY_RECOVERED_BACKEND_ID arm64"
    else
        aws ecr get-login-password | docker login --username AWS --password-stdin "$registry"
        docker pull "$base"
    fi
    git archive HEAD backend/content/student_textbook_views.py backend/content/student_textbook_catalog.json backend/content/test_student_textbook_library.py | tar -x -C "$scratch"
    cp deploy/my-library-stage/patch.py "$scratch/patch.py"
    cat > "$scratch/Dockerfile" <<'DOCKER'
ARG BASE
FROM ${BASE}
ARG RELEASE
LABEL org.opencontainers.image.amaris.library-source=${RELEASE}
COPY --chown=amaris:amaris backend/content/ /app/content/
COPY --chown=amaris:amaris patch.py /tmp/library-patch.py
RUN python /tmp/library-patch.py backend /app && rm /tmp/library-patch.py
DOCKER
    docker build --network none --build-arg BASE="$base" --build-arg RELEASE="$(git rev-parse HEAD)" -t "support-$component:sealed" "$scratch"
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
        --entrypoint python "support-$component:sealed" manage.py test content.test_student_textbook_library student_support --verbosity 2
    docker run --rm --network none -e DJANGO_DEBUG=true --entrypoint python "support-$component:sealed" \
        manage.py makemigrations student_support --check --dry-run
else
    mkdir "$scratch/feature" "$scratch/baseline"
    git archive "$frontend_base" frontend deploy/aws/frontend.Dockerfile | tar -x -C "$scratch/baseline"
    git archive "$release" frontend/app/api/student-support frontend/app/dashboard/complaint-or-suggestion \
        frontend/components/site/student-support-chat.tsx frontend/components/site/student-support-referral.tsx \
        frontend/lib/auth.ts frontend/lib/private-upstream.ts | tar -x -C "$scratch/feature"
    python deploy/student-support-stage/package.py "$scratch/feature/frontend" "$scratch/baseline/frontend"
    git archive HEAD frontend/app/dashboard/library/textbooks frontend/components/library/curriculum-textbook-shelf.tsx | tar -x -C "$scratch/baseline"
    exam_source=f8d737d4d5da5984a2e1d5909299033f02e1f7a0
    git archive "$exam_source" frontend/app/dashboard/exam-papers/page.tsx frontend/components/library/official-library-sources.tsx frontend/tests/student-exam-papers.test.mjs | tar -x -C "$scratch/baseline"
    python deploy/my-library-stage/patch.py frontend "$scratch/baseline/frontend"
    (
        cd "$scratch/baseline/frontend"
        npm ci --no-audit --no-fund
        node --test tests/student-exam-papers.test.mjs
    )
    docker build --build-arg NEXT_PUBLIC_SITE_URL=https://16.171.164.5 \
        --label "org.opencontainers.image.revision=$frontend_base" \
        --label "org.opencontainers.image.amaris.student-support-source=$release" \
        --label "org.opencontainers.image.amaris.library-source=$(git rev-parse HEAD)" \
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
    ("/dashboard/library/textbooks", (401,)),
    ("/dashboard/library", (200, 302, 303, 307, 308)),
    ("/dashboard/exam-papers", (200, 302, 303, 307, 308)),
    ("/dashboard/complaint-or-suggestion", (200, 302, 303, 307, 308)),
]:
    try:
        response = client.open(base + path, timeout=8)
    except HTTPError as error:
        response = error
    assert response.code in allowed, (path, response.code, allowed)
    if path in ("/dashboard/library", "/dashboard/exam-papers", "/dashboard/complaint-or-suggestion"):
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
