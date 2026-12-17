set -euo pipefail
account=110156539003
registry=$account.dkr.ecr.eu-north-1.amazonaws.com
image=$registry/amaris-staging-frontend@sha256:4b8457e360b38297b5902102910937ea37695f2f5a19dba3856ad2160e9acbdb
test "$(aws sts get-caller-identity --query Account --output text)" = "$account"
def="$(aws ecs describe-services --cluster amaris-ecs-staging --services amaris-web-staging-stateless --query 'services[0].taskDefinition' --output text)"
test "${def##*/}" = amaris-staging-admin-native-monitoring-full-candidate:15
deployed="$(aws ecs describe-task-definition --task-definition "$def" | jq -er '.taskDefinition.containerDefinitions[] | select(.name=="backend") | .image')"
test "$deployed" = "$image"
recovery="$(aws ecr describe-images --repository-name amaris-staging-frontend --image-ids imageTag=workflow-audit-rollback-web-50091454330-1 --query 'imageDetails[0].imageDigest' --output text 2>/dev/null || true)"
if [[ "$recovery" =~ ^sha256:[0-9a-f]{64}$ ]]; then
  image="$registry/amaris-staging-frontend@$recovery"
fi
printf 'AUDIT_BACKEND_BASE=%s\n' "$image" >> "$GITHUB_ENV"
scratch="$(mktemp -d)"
trap 'docker rm -f grade-backend grade-pg >/dev/null 2>&1 || true; docker network rm grade-isolated >/dev/null 2>&1 || true; docker logout "$registry" >/dev/null 2>&1 || true' EXIT
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
docker pull "$image" >/dev/null
docker create --name grade-backend --network none "$image" >/dev/null
docker cp grade-backend:/app/content "$scratch/content"
(cd "$scratch" && git apply --check "$GITHUB_WORKSPACE/deploy/student-grade-stage/backend.patch" && git apply "$GITHUB_WORKSPACE/deploy/student-grade-stage/backend.patch")
(cd "$scratch" && git apply --check "$GITHUB_WORKSPACE/deploy/student-grade-stage/tutor-audit-backend.patch" && git apply "$GITHUB_WORKSPACE/deploy/student-grade-stage/tutor-audit-backend.patch")
(cd "$scratch" && git apply --check "$GITHUB_WORKSPACE/deploy/student-grade-stage/tutor-audit-private-cache.patch" && git apply "$GITHUB_WORKSPACE/deploy/student-grade-stage/tutor-audit-private-cache.patch")
python - "$scratch/content/urls.py" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
text = p.read_text()
old = '    path("student/courses/", StudentCoursesView.as_view(), name="student-courses"),\n'
new = '    path("student/curriculum/", StudentCurriculumView.as_view(), name="student-curriculum"),\n'
assert text.count(old) == 1 and new not in text, "Exact student route anchor missing"
p.write_text(text.replace(old, old + new))
PY
docker cp grade-backend:/app/amaris_cms "$scratch/amaris_cms"
git diff 2826c2a039915471999e4e3dc91514338fbd8e97 2af856771526635e729c15130674f68907d7f1ea -- \
  backend/amaris_cms/settings.py backend/amaris_cms/storage.py \
  backend/content/library_admin.py \
  backend/content/library_storage.py backend/content/library_views.py \
  backend/content/migrations/0034_library_storage_routing.py \
  backend/content/services/video_requests.py backend/content/tasks.py \
  backend/content/test_video_requests.py backend/content/video_request_views.py \
  > "$scratch/s3-routing.patch"
test -s "$scratch/s3-routing.patch"
(cd "$scratch" && git apply -p2 --check s3-routing.patch && git apply -p2 s3-routing.patch)
# Overlay only the storage hooks where grade changes overlap the file definition.
python - "$scratch/content" <<'PY'
import re, sys
from pathlib import Path
root=Path(sys.argv[1])
model=root/"library_models.py"
s=model.read_text()
before='from .student_curriculum import'
assert s.count(before)==1
s=s.replace(before, 'from .library_storage import AWS_LIBRARY_PREFIX, RoutedLibraryStorage\n'+before)
old='    return f"library/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"'
assert s.count(old)==1
s=s.replace(old, '    prefix = AWS_LIBRARY_PREFIX if settings.AMARIS_TUTOR_LIBRARY_AWS_WRITES else "library/"\n    return f"{prefix}{uuid.uuid4().hex}{Path(filename).suffix.lower()}"')
s,count=re.subn(r'(?m)^(    file = models\.FileField\(upload_to=library_upload_path, )(?!storage=)',r'\g<1>storage=RoutedLibraryStorage(), ',s)
assert count==1
model.write_text(s)
tests=root/"test_library.py"
t=tests.read_text()
old='LibraryResource._meta.get_field("file").storage'
if old in t:
    if "from django.core.files.storage import storages" not in t:
        anchor="from django.core.files.uploadedfile import"
        assert t.count(anchor)==1
        t=t.replace(anchor,"from django.core.files.storage import storages\n"+anchor)
    t=t.replace(old,'storages["default"]')
# Freshly required curriculum is synthetic fixture input only; preserve every prior assertion.
if '"curriculum": "caps"' not in t:
    anchor='            "subject": "Mathematics",\n'
    assert t.count(anchor)==1
    t=t.replace(anchor,anchor+'            "curriculum": "caps",\n')
if '"user_metadata"' not in t:
    anchor='            "email_confirmed_at": "2026-10-01T12:00:00Z" if verified else None,\n'
    assert t.count(anchor)==1
    t=t.replace(anchor,anchor+'            "user_metadata": {"curriculum": "caps", "academic_level": "Grade 12"},\n')
search_start=t.index("    def test_search_type_filter_and_bounded_pagination(")
search_end=t.find("\n    def ",search_start+1)
assert search_end>search_start
search_fixture=t[search_start:search_end]
# In this retained staging fixture the pagination rows were previously Grade 10
# while the reader and the initial book are Grade 12. The scope regression
# is tested separately; pagination must use rows the reader can see.
mismatch='                level="Grade 10",'
if mismatch in search_fixture:
    assert search_fixture.count(mismatch)==1
    search_fixture=search_fixture.replace(mismatch,'                level="Grade 12",')
t=t[:search_start]+search_fixture+t[search_end:]
search_end=search_start+len(search_fixture)
if 'curriculum="caps"' not in search_fixture:
    anchor='        url = reverse("student-library")\n'
    assert search_fixture.count(anchor)==1, "Pagination fixture page lookup moved"
    fix='        LibraryResource.objects.filter(curriculum="").update(curriculum="caps")\n'
    search_fixture=search_fixture.replace(anchor,fix+anchor)
    t=t[:search_start]+search_fixture+t[search_end:]
tests.write_text(t)
PY
git show 2af856771526635e729c15130674f68907d7f1ea:backend/content/test_library.py > "$scratch/content/test_audit_tutor_library.py"
# Preserve the exact live migration lineage and append only the storage-state change.
model_migration="$scratch/content/migrations/0034_library_storage_routing.py"
test -f "$scratch/content/migrations/0036_student_curriculum_scope.py"
grep -Fq '0033_student_curriculum_scope' "$model_migration"
sed 's/0033_student_curriculum_scope/0036_student_curriculum_scope/' "$model_migration" > "$scratch/content/migrations/0037_library_storage_routing.py"
rm "$model_migration"
git diff 2af856771526635e729c15130674f68907d7f1ea 4440bf611088a151a6d5e8e4c104ccd12be1d926 -- \
  backend/content/tutor_personnel_admin.py \
  backend/content/test_tutor_dashboard.py backend/content/test_tutor_personnel.py > "$scratch/tutor-remaining.patch"
git diff 87e6030c1cd484899eedcdea4269a2f608c955ff^ 87e6030c1cd484899eedcdea4269a2f608c955ff -- \
  backend/content/live_class_views.py backend/content/test_live_classes.py > "$scratch/booking-readiness.patch"
(cd "$scratch" && git apply -p2 --check tutor-remaining.patch && git apply -p2 tutor-remaining.patch)
# The serving image already has a newer confirmed_tutor_payments ledger.
# Keep that service/serializer and overlay only the pending booking disclosure guard.
python - "$scratch/content/tutor_views.py" <<'PY'
import sys
from pathlib import Path
path=Path(sys.argv[1])
s=path.read_text()
assert "confirmed_tutor_payments(request.user," in s
old="""            paid = booking.status in (
                LiveClassBooking.Status.CONFIRMED,
                LiveClassBooking.Status.COMPLETED,
            )
            academic_editable = bool(paid and booking.gateway_verified_at and booking.slot.ends_at <= now)"""
new="""            paid = bool(booking.gateway_verified_at and booking.status in (
                LiveClassBooking.Status.CONFIRMED,
                LiveClassBooking.Status.COMPLETED,
            ))
            academic_editable = bool(paid and booking.slot.ends_at <= now)"""
if s.count(old)==1:
    path.write_text(s.replace(old,new))
else:
    assert s.count(new)==1, "Exact booking disclosure guard needs manual review"
PY
(cd "$scratch" && git apply -p2 --check booking-readiness.patch && git apply -p2 booking-readiness.patch)
chmod -R a+rX "$scratch/content" "$scratch/amaris_cms"
mkdir "$scratch/builder"
docker build -f deploy/student-grade-stage/restic.Dockerfile -t amaris-grade:restic-build "$scratch/builder"
restic_container="$(docker create --network none amaris-grade:restic-build)"
docker cp "$restic_container:/out/restic" "$scratch/restic"
docker rm "$restic_container" >/dev/null
test -x "$scratch/restic"
# Alpine upstream's signed ARM64 mirror is lagging behind the already
# patched stable-tree recipes. Fetch those immutable packaging commits.
aports="$scratch/builder/aports"
git init -q "$aports"
git -C "$aports" remote add origin https://github.com/alpinelinux/aports.git
git -C "$aports" config remote.origin.promisor true
git -C "$aports" config remote.origin.partialclonefilter blob:none
git -C "$aports" config extensions.partialClone origin
busybox_src=6886ccb041fe43c9cf0f1a76ad3d9a1f2a24785c
sqlite_src=89bcb58d7a77890bb005e6d62cb20731fa2c0c02
git -C "$aports" fetch --no-tags --depth=1 --filter=blob:none origin "$busybox_src" "$sqlite_src"
git -C "$aports" sparse-checkout set main/busybox main/sqlite
git -C "$aports" checkout --detach "$busybox_src"
git -C "$aports" checkout "$sqlite_src" -- main/sqlite
grep -Fx 'pkgrel=35' "$aports/main/busybox/APKBUILD"
grep -Fx 'pkgrel=1' "$aports/main/sqlite/APKBUILD"
rm -rf "$aports/.git"
docker build --build-arg EXACT_AMARIS_BASE="$image" \
  -f "$GITHUB_WORKSPACE/deploy/student-grade-stage/alpine-signed-fixes.Dockerfile" \
  -t amaris-grade:alpine-signed-fixes "$scratch/builder"
printf 'ALPINE_APORTS_BUSYBOX=%s\nALPINE_APORTS_SQLITE=%s\n' "$busybox_src" "$sqlite_src"
runtime_user="$(docker image inspect --format '{{.Config.User}}' "$image")"
[[ "$runtime_user" =~ ^[a-zA-Z0-9_:-]+$ ]]
cat > "$scratch/Dockerfile" <<EOF
FROM amaris-grade:alpine-signed-fixes AS signed-fixes
FROM $image
USER root
RUN grep -Eq '^3\\.23\\.' /etc/alpine-release && apk upgrade --no-cache alpine-keys apk-tools && sed -i 's@/alpine/v3\\.23/@/alpine/v3.24/@g' /etc/apk/repositories && grep -Fq /v3.24/ /etc/apk/repositories && apk upgrade --no-cache --available && grep -Eq '^3\\.24\\.' /etc/alpine-release && apk info -v busybox ssl_client sqlite-libs
RUN --mount=type=bind,from=signed-fixes,source=/out,target=/signed-fixes,ro cd /signed-fixes && sha256sum -c SHA256SUMS && cp ./*.rsa.pub /etc/apk/keys/ && apk verify ./*.apk && apk add --no-cache --upgrade ./*.apk && for key in ./*.rsa.pub; do rm "/etc/apk/keys/\${key##*/}"; done && apk info -v busybox busybox-binsh ssl_client sqlite-libs
USER $runtime_user
COPY --chown=amaris:amaris content/ /app/content/
COPY --chown=amaris:amaris amaris_cms/ /app/amaris_cms/
COPY --chmod=0755 restic /usr/local/bin/restic
EOF
docker build --label "org.opencontainers.image.amaris.grade-source=$GITHUB_SHA" --tag amaris-grade:backend "$scratch"
