# syntax=docker/dockerfile:1
# Static console: build with Node, serve the read-only bundle with unprivileged nginx.
FROM node:22-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY index.html vite.config.ts tsconfig.json eslint.config.js ./
COPY public ./public
COPY src ./src
COPY scripts ./scripts

RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine

USER root

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
COPY docker-entrypoint.d/40-console-config.sh /docker-entrypoint.d/40-console-config.sh
RUN chmod 755 /docker-entrypoint.d/40-console-config.sh \
    && chown -R 101:101 /usr/share/nginx/html

USER 101:101

EXPOSE 8080
