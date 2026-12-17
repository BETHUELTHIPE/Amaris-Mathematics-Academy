# Compile the pinned Alpine 3.24 stable security recipes on native ARM64.
# The transient build key is not exported; apk verifies each output signature.
ARG EXACT_AMARIS_BASE
FROM ${EXACT_AMARIS_BASE} AS build
USER root
RUN grep -Eq '^3\.23\.' /etc/alpine-release \
    && apk upgrade --no-cache alpine-keys apk-tools \
    && sed -i 's@/alpine/v3\.23/@/alpine/v3.24/@g' /etc/apk/repositories \
    && apk upgrade --no-cache --available \
    && grep -Eq '^3\.24\.' /etc/alpine-release \
    && apk add --no-cache alpine-sdk sudo zip \
    && adduser -D packagebuilder \
    && addgroup packagebuilder abuild \
    && printf '%s\n' '%abuild ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/abuild-ci \
    && chmod 0440 /etc/sudoers.d/abuild-ci
COPY --chown=packagebuilder:abuild aports/ /home/packagebuilder/aports/
USER packagebuilder
ENV HOME=/home/packagebuilder
WORKDIR /home/packagebuilder
RUN abuild-keygen -a -i -n \
    && cd /home/packagebuilder/aports/main/sqlite && abuild -r \
    && cd /home/packagebuilder/aports/main/busybox && abuild -r
USER root
RUN mkdir /out \
    && set -- /home/packagebuilder/.abuild/*.pub \
    && test "$#" -eq 1 && cp "$1" /out/amaris-alpine-qa-signing.rsa.pub \
    && for pkg in busybox-1.37.0-r35 busybox-binsh-1.37.0-r35 ssl_client-1.37.0-r35 sqlite-libs-3.54.1-r1; do \
       f="$(find /home/packagebuilder/packages -type f -name "$pkg.apk")"; \
       test -f "$f" && apk verify "$f" && cp "$f" /out/ || exit 1; \
    done \
    && cd /out && sha256sum *.apk > SHA256SUMS
FROM scratch
COPY --from=build /out/ /out/
