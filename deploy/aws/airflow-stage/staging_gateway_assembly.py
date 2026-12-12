"""Render only the protected Airflow include into the existing staging CMS command."""
from pathlib import Path
import ipaddress
import re

NGINX_ROOT="/etc/nginx"
CERT_DIR="/tmp/amaris-airflow-gateway-private"
PARAMETER_PATH="/amaris/staging/airflow/private-ui-mtls/v1/"
KEYS={
  "AMARIS_AIRFLOW_GATEWAY_CERT":"gateway-certificate",
  "AMARIS_AIRFLOW_GATEWAY_KEY":"gateway-private-key",
  "AMARIS_AIRFLOW_RELAY_CA":"relay-ca",
}
_ALLOWED_HOSTS=("16.171.164.5","51.20.206.175")


def render(cms, relay_ip, parameter_prefix, directory):
    addr=ipaddress.IPv4Address(relay_ip)
    if not addr.is_private or addr.is_loopback or addr.is_link_local:
        raise ValueError("The relay must be on the approved staging private interface")
    if not re.fullmatch(r"arn:aws:ssm:eu-north-1:110156539003:parameter"+PARAMETER_PATH,parameter_prefix):
        raise ValueError("Only the pinned staging trust scope is allowed")
    command=cms.get("command",[])
    entry=cms.get("entryPoint",[])
    scripts=[("command",i,v) for i,v in enumerate(command) if "listen 8080" in v and "conf.d/" in v]
    scripts+=[("entryPoint",i,v) for i,v in enumerate(entry) if "listen 8080" in v and "conf.d/" in v]
    if len(scripts)!=1:
        raise ValueError("Staging gateway command no longer matches the known contract")
    field,index,script=scripts[0]
    prefix="/etc/nginx/conf.d/"
    if script.count("listen 8080")!=1 or "/airflow" in script or prefix not in script:
        raise ValueError("Cannot attach an Airflow route to an ambiguous gateway")
    check=re.search(r"(^[ \t]*listen 8080[^;\n]*;[^\n]*\n)",script,re.M)
    if not check:
        raise ValueError("The gateway server block could not be located")
    include="include /etc/nginx/amaris-airflow-staging-server.inc;\n"
    script=script[:check.end()]+include+script[check.end():]
    private=Path(directory)
    server=(private/"operator-gateway-mtls.nginx.template").read_text()
    cookies=(private/"native-airflow-cookies.nginx.template").read_text()
    replacements={
      "__DJANGO_INTERNAL_GATEWAY__":"127.0.0.1:8000",
      "__STAGING_HTTPS_HOST__":"$amaris_stage_airflow_host",
      "__AIRFLOW_RELAY_PRIVATE_IP__":str(addr),
      "__AIRFLOW_RELAY_CA_PATH__":CERT_DIR+"/relay-ca.pem",
      "__AIRFLOW_GATEWAY_CERT_PATH__":CERT_DIR+"/gateway.pem",
      "__AIRFLOW_GATEWAY_KEY_PATH__":CERT_DIR+"/gateway.key",
    }
    for key,value in replacements.items():
        if key not in server:raise ValueError("Unexpected private relay gateway template")
        server=server.replace(key,value)
    if "__AIRFLOW_" in server or "__STAGING_" in server or "__DJANGO_" in server:
        raise ValueError("Incomplete private relay substitution")
    # Restrict the internal authorization call to the two already approved
    # staging origins. No caller-supplied arbitrary upstream host is accepted.
    mapping="map $host $amaris_stage_airflow_host {\n    default invalid.staging;\n"
    mapping+="".join(f"    {origin} {origin};\n" for origin in _ALLOWED_HOSTS)+"}\n"
    # The private relay terminates at localhost. For native form POSTs only,
    # attest the actual browser Origin AND Referer before translating them
    # to the loopback origin that Flask-WTF uses for strict TLS CSRF checks.
    mapping+='map "$request_method|$host|$http_origin|$http_referer" $amaris_airflow_bad_post {\n'
    mapping+="    default 0;\n"
    for origin in _ALLOWED_HOSTS:
        safe=origin.replace(".", "[.]")
        mapping+=f"    ~^POST[|]{safe}[|]https://{safe}[|]https://{safe}/airflow/ 0;\n"
    mapping+="    ~^POST[|] 1;\n}\n"
    mapping+='map "$request_method|$amaris_airflow_bad_post" $amaris_airflow_loopback_origin { default ""; "POST|0" "https://localhost:8443"; }\n'
    mapping+='map "$request_method|$amaris_airflow_bad_post" $amaris_airflow_loopback_referer { default ""; "POST|0" "https://localhost:8443/airflow/"; }\n'
    prep=r'''umask 077
mkdir -m 0700 /tmp/amaris-airflow-gateway-private
printf '%s\n' "$AMARIS_AIRFLOW_GATEWAY_CERT" > /tmp/amaris-airflow-gateway-private/gateway.pem
printf '%s\n' "$AMARIS_AIRFLOW_GATEWAY_KEY" > /tmp/amaris-airflow-gateway-private/gateway.key
printf '%s\n' "$AMARIS_AIRFLOW_RELAY_CA" > /tmp/amaris-airflow-gateway-private/relay-ca.pem
unset AMARIS_AIRFLOW_GATEWAY_CERT AMARIS_AIRFLOW_GATEWAY_KEY AMARIS_AIRFLOW_RELAY_CA
umask 022
'''.replace("\\$","$")
    if any(delimiter in s for delimiter,s in (("AMARIS_PRIVATE_AIRFLOW_SERVER_END",server),("AMARIS_PRIVATE_AIRFLOW_MAP_END",cookies+mapping))):
        raise ValueError("Unsafe configuration delimiter")
    prep+="cat > /etc/nginx/amaris-airflow-staging-server.inc <<'AMARIS_PRIVATE_AIRFLOW_SERVER_END'\n"+server+"\nAMARIS_PRIVATE_AIRFLOW_SERVER_END\n"
    prep+="cat > /etc/nginx/conf.d/00-amaris-airflow-stage-maps.conf <<'AMARIS_PRIVATE_AIRFLOW_MAP_END'\n"+mapping+cookies+"\nAMARIS_PRIVATE_AIRFLOW_MAP_END\n"
    cms[field][index]="set -eu\n"+prep+script
    old={s["name"] for s in cms.get("secrets",[])}|{e["name"] for e in cms.get("environment",[])}
    if old.intersection(KEYS):
        raise ValueError("Existing Airflow trust inputs would be overwritten")
    cms["secrets"]=cms.get("secrets",[])+[{"name":k,"valueFrom":parameter_prefix+v} for k,v in KEYS.items()]
    return cms
