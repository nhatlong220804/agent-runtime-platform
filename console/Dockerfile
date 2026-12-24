# syntax=docker/dockerfile:1
# Static console: build with Node, serve the read-only bundle with unprivileged nginx.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY index.html vite.config.ts tsconfig.json eslint.config.js ./
COPY public ./public
COPY src ./src
COPY scripts ./scripts

RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine@sha256:65e3e85dbaed8ba248841d9d58a899b6197106c23cb0ff1a132b7bfe0547e4c0

USER root

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
COPY docker-entrypoint.d/40-console-config.sh /docker-entrypoint.d/40-console-config.sh
RUN chmod 755 /docker-entrypoint.d/40-console-config.sh \
    && chown -R 101:101 /usr/share/nginx/html

USER 101:101

EXPOSE 8080
