# TEMPORARY: build main with PR 664 (website pages only) for the ARM64 staging servers, check it, publish. Deploys nothing.
set -euo pipefail
account=110156539003; registry=$account.dkr.ecr.eu-north-1.amazonaws.com; repo=$registry/amaris-staging-frontend
test "$(aws sts get-caller-identity --query Account --output text)" = "$account"
trap 'docker logout "$registry" >/dev/null 2>&1 || true' EXIT
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
case "$1" in
build)
  docker build -q --build-arg NEXT_PUBLIC_SITE_URL=https://16.171.164.5 --label "amaris.source=$GITHUB_SHA" -t rel:frontend -f deploy/aws/frontend.Dockerfile frontend > /tmp/f.id
  test "$(docker image inspect --format '{{.Architecture}}' rel:frontend)" = arm64
  ;;
check)
  docker run --rm --network none --entrypoint node --mount "type=bind,source=$PWD/deploy/tmp-staging-release/response-policy.mjs,target=/app/policy.mjs,readonly" rel:frontend /app/policy.mjs
  docker run --rm --network none --entrypoint sh rel:frontend -c 'find /app -name motion.js | grep -q . && find /app -name "red-hat-display*.woff2" | grep -q . && grep -rqF "Show more courses" /app && grep -rqF "Three ways to get unstuck" /app&& grep -rqF "Three ways to get unstuck" /app grep -rqF "Three ways to get unstuck" /app && grep -rqF "Tutor tools" /app && grep -rqF "A new stage appears once the academy has confirmed it" /app' && echo NEW_DESIGN_IN_BUILD
  ;;
push)
  for c in frontend; do
    tag="pr664-$c-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
    docker tag "rel:$c" "$repo:$tag"; docker push -q "$repo:$tag" >/dev/null
    digest="$(aws ecr describe-images --repository-name amaris-staging-frontend --image-ids "imageTag=$tag" --query 'imageDetails[0].imageDigest' --output text)"
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
    echo "PUBLISHED $c $digest $tag"
    echo "$c=$digest" >> "$GITHUB_OUTPUT"
  done
  ;;
esac
