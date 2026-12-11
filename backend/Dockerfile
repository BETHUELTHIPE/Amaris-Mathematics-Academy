ARG AMARIS_IMAGE_VARIANT=django-runtime

FROM golang:1.27.3-bookworm AS restic-builder

ARG RESTIC_VERSION=0.19.1
ARG RESTIC_SOURCE_SHA256=bb9b1a19040744d26d8a79be029d4e6b189c45ccc9d8831d7fe367d3c33df725

ENV CGO_ENABLED=0 \
    GOTOOLCHAIN=local

WORKDIR /build

RUN apt-get update \
    && apt-get install --no-install-recommends -y ca-certificates curl \
    && curl --fail --show-error --silent --location \
         --output /tmp/restic.tar.gz \
         "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic-${RESTIC_VERSION}.tar.gz" \
    && echo "${RESTIC_SOURCE_SHA256}  /tmp/restic.tar.gz" | sha256sum --check --strict \
    && tar -xzf /tmp/restic.tar.gz --strip-components=1 \
    && go get golang.org/x/crypto@v0.57.0 \
              golang.org/x/net@v0.60.0 \
              golang.org/x/text@v0.42.0 \
              google.golang.org/grpc@v1.83.2 \
              github.com/klauspost/compress@v1.20.2 \
    && test "$(go list -m -f '{{.Version}}' golang.org/x/crypto)" = "v0.57.0" \
    && test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = "v0.60.0" \
    && test "$(go list -m -f '{{.Version}}' golang.org/x/text)" = "v0.42.0" \
    && test "$(go list -m -f '{{.Version}}' google.golang.org/grpc)" = "v1.83.2" \
    && test "$(go list -m -f '{{.Version}}' github.com/klauspost/compress)" = "v1.20.2" \
    && go get github.com/go-jose/go-jose/v4@v4.1.6 golang.org/x/net@v0.62.0 \
    && test "$(go list -m -f '{{.Version}}' github.com/go-jose/go-jose/v4)" = "v4.1.6" \
    && test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = "v0.62.0" \
    && test "$(go env GOVERSION)" = "go1.27.3" \
    && mkdir -p /out \
    && go build -trimpath -buildvcs=false -ldflags="-s -w" -o /out/restic ./cmd/restic \
    && /out/restic version \
    && go version -m /out/restic \
    && rm -f /tmp/restic.tar.gz \
    && rm -rf /var/lib/apt/lists/*

FROM python:3.13.15-slim AS django-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install --no-install-recommends -y ca-certificates libpq5 postgresql-client \
    && rm -rf /var/lib/apt/lists/*

COPY --from=restic-builder /out/restic /usr/local/bin/restic
RUN chmod 0755 /usr/local/bin/restic \
    && restic version

COPY requirements.txt ./
RUN pip install --upgrade pip \
    && pip install -r requirements.txt \
    && pip install --upgrade --force-reinstall "setuptools>=78.1.1" "msgpack>=1.2.1,<2.0" \
    && find /usr/local/lib/python3.13/site-packages -maxdepth 1 -type d \
         \( -name 'msgpack-1.1.2.dist-info' -o -name 'setuptools-70.3.0.dist-info' \) \
         -exec rm -rf {} + \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip \
              /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
    && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13

COPY . ./
RUN groupadd --system amaris \
    && useradd --system --gid amaris --home-dir /app amaris \
    && mkdir -p /app/staticfiles /app/media \
    && chmod +x /app/entrypoint.sh /app/ops/*.sh \
    && chown -R amaris:amaris /app

USER amaris

EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["gunicorn", "amaris_cms.asgi:application", "--config", "/app/gunicorn.conf.py"]

# Optional single-container deployment. The default final stage remains Django.
# Airflow has its own dependency environment; never install it into Django's.
FROM django-runtime AS shared-airflow
USER root
ARG AMARIS_AIRFLOW_INCLUDE_FAB=true
RUN if [ "$AMARIS_AIRFLOW_INCLUDE_FAB" = "true" ]; then set -- 'apache-airflow-providers-fab==3.9.0'; else set --; fi \
    && python -m venv /opt/airflow-venv \
    && /opt/airflow-venv/bin/pip install --no-cache-dir \
      "apache-airflow[postgres]==3.3.2" "$@" \
      --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.3.2/constraints-3.13.txt \
    && /opt/airflow-venv/bin/pip install --no-cache-dir --upgrade --no-deps \
       'certifi==2026.10.18' 'dnspython==2.9.2' 'msgpack==1.2.3' 'urllib3==2.8.0' 'setuptools>=78.1.1' \
    && /opt/airflow-venv/bin/pip check \
    && rm -rf /opt/airflow-venv/lib/python3.13/site-packages/pip \
              /opt/airflow-venv/lib/python3.13/site-packages/pip-*.dist-info \
              /opt/airflow-venv/bin/pip /opt/airflow-venv/bin/pip3 /opt/airflow-venv/bin/pip3.13 \
    && mkdir -p /opt/airflow \
    && chown amaris:amaris /opt/airflow
USER amaris
CMD ["python", "/app/ops/shared_airflow/run.py"]

# Select the optional image stage at build time with AMARIS_IMAGE_VARIANT=shared-airflow.
FROM ${AMARIS_IMAGE_VARIANT} AS final
