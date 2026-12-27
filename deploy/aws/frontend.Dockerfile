FROM node:24-bookworm-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
COPY vendor/ ./vendor/
RUN npm ci --include=dev --no-audit --no-fund \
    && npm install --no-save --package-lock=false --no-audit --no-fund \
       nitro@3.0.260903-beta @tailwindcss/vite@4.3.3
COPY . .
ARG NEXT_PUBLIC_SITE_URL
RUN NODE_ENV=production NITRO_PRESET=node_cluster npm exec -- vite build --config vite.node.config.ts

FROM node:24-bookworm-slim AS runtime

ENV NODE_ENV=production HOST=0.0.0.0 PORT=3000
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade \
       login passwd libpam-modules libpam-modules-bin libpam-runtime libpam0g libzstd1 zlib1g \
       bsdutils libblkid1 libc-bin libc6 libmount1 libsmartcols1 libuuid1 mount util-linux util-linux-extra \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libc6)" ge '2.36-9+deb12u15' \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' util-linux)" ge '2.38.1-5+deb12u4' \
    && rm -rf /var/lib/apt/lists/*
# The production entry point only needs Node and the built Nitro application.
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx
COPY --from=build --chown=node:node /app/.output ./.output
COPY --from=build --chown=node:node /app/node/cluster.mjs ./cluster.mjs
USER node
EXPOSE 3000
# Four workers at most, or as many as WEB_WORKERS says.
CMD ["node", "cluster.mjs"]
