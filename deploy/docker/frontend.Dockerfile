# 前端镜像（P4-09）：Node 22 构建静态资源，Nginx 提供 SPA 静态服务。构建上下文为仓库根目录：
#   docker build -f deploy/docker/frontend.Dockerfile -t heritagelink-frontend:dev .
FROM node:22-alpine AS build

ARG NPM_REGISTRY=https://registry.npmjs.org/

WORKDIR /workspace/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry="$NPM_REGISTRY"

COPY frontend/ ./
RUN npm run build

FROM nginx:stable-alpine

ARG APK_MIRROR=""

RUN if [ -n "${APK_MIRROR}" ]; then \
        sed -i "s|https://dl-cdn.alpinelinux.org|${APK_MIRROR}|g; s|http://dl-cdn.alpinelinux.org|${APK_MIRROR}|g" /etc/apk/repositories; \
    fi \
    && apk upgrade --no-cache

COPY deploy/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /workspace/frontend/dist/ /usr/share/nginx/html/

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1/healthz"]

CMD ["nginx", "-g", "daemon off;"]
