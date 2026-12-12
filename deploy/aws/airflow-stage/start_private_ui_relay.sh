#!/bin/sh
# Private Airflow relay only; run from the reviewed staging ECS task.
set -eu
umask 077
: "${AMARIS_AIRFLOW_RELAY_PRIVATE_ADDRESS:?Missing staging private listener}"
: "${AMARIS_AIRFLOW_RELAY_CERT:?Missing staging relay certificate}"
: "${AMARIS_AIRFLOW_RELAY_KEY:?Missing staging relay key}"
: "${AMARIS_AIRFLOW_GATEWAY_CA:?Missing staging gateway CA}"
case "$AMARIS_AIRFLOW_RELAY_PRIVATE_ADDRESS" in
  10.*|172.16.*|172.17.*|172.18.*|172.19.*|172.2[0-9].*|172.3[01].*|192.168.*) ;;
  *) exit 2 ;;
esac
if printf '%s\n' "$AMARIS_AIRFLOW_RELAY_PRIVATE_ADDRESS" | grep -Eqv '^([0-9]{1,3}\.){3}[0-9]{1,3}$'; then
  exit 2
fi
work="$(mktemp -d /tmp/amaris-airflow-relay.XXXXXX)"
for i in $(seq 1 30); do
  if [ -s /run/amaris-airflow-relay/local-ca.pem ] && [ ! -L /run/amaris-airflow-relay/local-ca.pem ]; then break; fi
  sleep 2
done
test -s /run/amaris-airflow-relay/local-ca.pem
printf '%s\n' "$AMARIS_AIRFLOW_RELAY_CERT" > "$work/relay.pem"
printf '%s\n' "$AMARIS_AIRFLOW_RELAY_KEY" > "$work/relay.key"
printf '%s\n' "$AMARIS_AIRFLOW_GATEWAY_CA" > "$work/gateway-ca.pem"
unset AMARIS_AIRFLOW_RELAY_CERT AMARIS_AIRFLOW_RELAY_KEY AMARIS_AIRFLOW_GATEWAY_CA
sed -e "s#__AIRFLOW_PRIVATE_TASK_ADDRESS__#$AMARIS_AIRFLOW_RELAY_PRIVATE_ADDRESS#" \
  -e 's#__AIRFLOW_RELAY_CERT_NAME__#airflow-relay.staging.amaris.internal#' \
  -e "s#__AIRFLOW_RELAY_CERT_PATH__#$work/relay.pem#" \
  -e "s#__AIRFLOW_RELAY_KEY_PATH__#$work/relay.key#" \
  -e "s#__AIRFLOW_GATEWAY_CLIENT_CA_PATH__#$work/gateway-ca.pem#" \
  -e 's#__AIRFLOW_LOOPBACK_CA_PATH__#/run/amaris-airflow-relay/local-ca.pem#' \
  /amaris-relay/private-ui-relay.nginx.template > "$work/nginx.conf"
nginx -t -c "$work/nginx.conf"
exec nginx -c "$work/nginx.conf" -g 'daemon off;'
