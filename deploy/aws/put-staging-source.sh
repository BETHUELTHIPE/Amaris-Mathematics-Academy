#!/usr/bin/env bash
# Store ONE staging source setting as an encrypted SSM parameter.
# The value is read from stdin (never from argv, so it cannot appear in process lists or shell history):
#
#   printf '%s' "$VALUE" | deploy/aws/put-staging-source.sh DATABASE_URL
#   deploy/aws/put-staging-source.sh SUPABASE_S3_SECRET_ACCESS_KEY < ./secret.txt
#
# deploy/aws/staging-config.py reads every parameter under $STAGING_SOURCE_SSM_PREFIX
# (default /amaris/aws-staging/source). Run with credentials that may call ssm:PutParameter.
set -euo pipefail

key="${1:-}"
if [[ ! "$key" =~ ^[A-Z][A-Z0-9_]{1,63}$ ]]; then
  echo "Usage: put-staging-source.sh SETTING_NAME < value   (upper-case letters, digits, underscores)" >&2
  exit 2
fi
prefix="${STAGING_SOURCE_SSM_PREFIX:-/amaris/aws-staging/source}"
prefix="${prefix%/}"

umask 077
tmp="$(mktemp)"
trap 'rm -f -- "$tmp"' EXIT
value="$(cat)"
if [[ -z "$value" ]]; then
  echo "Refusing to store an empty value for $key." >&2
  exit 2
fi
printf '%s' "$value" > "$tmp"
if (( $(wc -c < "$tmp") > 4096 )); then
  echo "Value for $key exceeds the 4096-byte standard parameter limit." >&2
  exit 2
fi
aws ssm put-parameter --name "$prefix/$key" --type SecureString --overwrite \
  --value "file://$tmp" --query Version --output text >/dev/null
echo "Stored $prefix/$key"
