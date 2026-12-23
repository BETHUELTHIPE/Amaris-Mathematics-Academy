# TEMPORARY: the queue's image was removed from the private registry. Put the same official version back and scan it.
set -euo pipefail
reg=110156539003.dkr.ecr.eu-north-1.amazonaws.com; repo=amaris-staging-frontend; src=valkey/valkey:8.1.13-alpine
aws ecr get-lifecycle-policy --repository-name $repo --query lifecyclePolicyText --output text 2>/dev/null | cut -c1-900 | sed 's/^/LOOK LIFECYCLE /' || echo "LOOK LIFECYCLE none"
aws ecr get-login-password | docker login -u AWS --password-stdin "$reg" >/dev/null; trap 'docker logout "$reg" >/dev/null' EXIT
docker pull -q --platform linux/arm64 $src >/dev/null
docker run --rm --network none --platform linux/arm64 --entrypoint valkey-server $src --version | sed 's/^/LOOK /'
docker tag $src "$reg/$repo:stage-valkey-recovery-813-$GITHUB_RUN_ID"; docker push -q "$reg/$repo:stage-valkey-recovery-813-$GITHUB_RUN_ID" >/dev/null
d=$(aws ecr describe-images --repository-name $repo --image-ids imageTag=stage-valkey-recovery-813-$GITHUB_RUN_ID --query 'imageDetails[0].imageDigest' --output text)
[[ "$d" =~ ^sha256:[a-f0-9]{64}$ ]]; echo "LOOK PUSHED $d"; echo "VALKEY_DIGEST=$d" >> "$GITHUB_ENV"
docker tag $src rel:valkey
