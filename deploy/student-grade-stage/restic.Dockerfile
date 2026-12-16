FROM golang:1.27.5-bookworm
ARG RESTIC_VERSION=0.19.1
ARG RESTIC_SOURCE_SHA256=bb9b1a19040744d26d8a79be029d4e6b189c45ccc9d8831d7fe367d3c33df725
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /build
RUN apt-get update && apt-get install --no-install-recommends -y ca-certificates curl \
    && curl --fail --show-error --silent --location --proto '=https' \
         --output /tmp/restic.tar.gz \
         "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic-${RESTIC_VERSION}.tar.gz" \
    && echo "${RESTIC_SOURCE_SHA256}  /tmp/restic.tar.gz" | sha256sum --check --strict \
    && tar -xzf /tmp/restic.tar.gz --strip-components=1 \
    && go get golang.org/x/crypto@v0.60.0 golang.org/x/net@v0.64.0 golang.org/x/text@v0.44.0 \
              google.golang.org/grpc@v1.83.2 github.com/klauspost/compress@v1.20.2 \
              github.com/go-jose/go-jose/v4@v4.1.6 \
    && test "$(go list -m -f '{{.Version}}' golang.org/x/net)" = v0.64.0 \
    && test "$(go env GOVERSION)" = go1.27.5 \
    && mkdir /out \
    && go build -trimpath -buildvcs=false -ldflags="-s -w" -o /out/restic ./cmd/restic \
    && go version -m /out/restic \
    && /out/restic version
