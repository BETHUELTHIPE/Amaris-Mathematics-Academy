"""TEMPORARY: copies staging's Supabase secret key into AWS. Prints outcomes only, never a value."""

import json
import os
import urllib.error
import urllib.request

import boto3

REF, NAME = "atyhhjwwxgzeurnwayay", "/amaris/staging/website/supabase-secret-key"


def get(url, **headers):
    request = urllib.request.Request(url, headers={"User-Agent": "curl/8.5.0", **headers})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Refused with status {error.code}") from None


keys = get(
    f"https://api.supabase.com/v1/projects/{REF}/api-keys?reveal=true",
    Authorization=f"Bearer {os.environ['TOKEN']}",
)
secret = next((k["api_key"] for k in keys if k.get("type") == "secret"), None)
legacy = next((k["api_key"] for k in keys if k.get("name") == "service_role"), None)
key = secret or legacy
if not key or "·" in key or "*" in key:
    raise SystemExit("No readable secret key")
print(f"::add-mask::{key}")
print("Kind:", "secret" if secret else "service role")
get(f"https://{REF}.supabase.co/auth/v1/admin/users?per_page=1", apikey=key, Authorization=f"Bearer {key}")
print("Supabase accepts the key")
ssm = boto3.client("ssm", region_name="eu-north-1")
ssm.put_parameter(Name=NAME, Value=key, Type="SecureString", Overwrite=True)
print("Stored:", ssm.get_parameter(Name=NAME, WithDecryption=True)["Parameter"]["Value"] == key)
