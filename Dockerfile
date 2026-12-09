# Meghna web — Vite build served by nginx, which also proxies /api (HTTP + websocket) to the API.

FROM node:22-bookworm-slim AS builder

WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY tsconfig.json vite.config.ts index.html ./
COPY public ./public
COPY src ./src
RUN npm run build


FROM nginx:1.27-alpine AS runtime

# API_UPSTREAM is the one thing that changes between compose and a hosted deploy; the nginx image
# renders nginx/templates into conf.d at start-up, filtered so only that variable is substituted.
ENV API_UPSTREAM=api:8000 \
    NGINX_ENVSUBST_FILTER=API_UPSTREAM

RUN rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/default.conf
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
RUN sed -i 's/\r$//' /etc/nginx/templates/default.conf.template
COPY --from=builder /build/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1
