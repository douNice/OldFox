# ==============================================================================
# AstraQuant - Multi-stage Production Dockerfile
# ==============================================================================

# ------------------------------------------------------------------------------
# Stage 1: Build Vue 3 Production Frontend
# ------------------------------------------------------------------------------
FROM node:26-slim AS frontend-builder

WORKDIR /build

ARG ASTRA_EDITION=gate
ARG ASTRA_SITE_URL="https://gate.astraquant.top"
ARG ASTRA_REPO_URL=""
ARG ASTRA_STRICT_PROMO_MODE=0

ENV NODE_ENV=development \
    VITE_ASTRA_EDITION=${ASTRA_EDITION} \
    ASTRA_SITE_URL=${ASTRA_SITE_URL} \
    ASTRA_REPO_URL=${ASTRA_REPO_URL} \
    ASTRA_STRICT_PROMO_MODE=${ASTRA_STRICT_PROMO_MODE}

# 先安装依赖利用 Docker 缓存层
COPY src/web/package.json src/web/package-lock.json ./
RUN npm ci --prefer-offline || npm install

# 复制前端源码并构建
COPY src/web/ ./
# 若 public/images 为外部软链接则解绑防范构建断链
RUN rm -rf public/images && mkdir -p public/images
# 落地页与 /docs 文档以 /images/*.png 引用文档截图（本地由软链接指向 docs/images），
# 解绑软链接后必须从构建上下文补回，否则 Vite 构建与容器静态挂载会缺失新截图
COPY src/api/docs/images/ ./public/images/
RUN npm run build

# ------------------------------------------------------------------------------
# Stage 2: Python 3.14 Runtime Container
# ------------------------------------------------------------------------------
FROM python:3.14-slim AS runtime

WORKDIR /app

# 安装必要的运行时工具与时区数据
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    tzdata \
    procps \
    && rm -rf /var/lib/apt/lists/*

# 设置环境变量：Python 输出直冲控制台、时区默认北京时间、PYTHONPATH 指向 src/api/ 包根
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src/api \
    TZ=Asia/Shanghai

# 安装 Python 后端核心依赖
COPY src/api/requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# 从 Stage 1 复制已编译好的静态资源（FastAPI 会自动在 src/web/dist 挂载）
COPY --from=frontend-builder /build/dist /app/src/web/dist

# 复制应用代码
COPY src/api/astra_backend/ /app/src/api/astra_backend/
COPY src/api/astra_gateway/ /app/src/api/astra_gateway/
COPY src/api/scripts/ /app/src/api/scripts/
COPY src/api/deploy/ /app/src/api/deploy/
COPY src/api/docs/ /app/src/api/docs/
COPY src/api/env.example /app/src/api/env.example
COPY src/api/data/prompt_library.json /app/src/api/data/prompt_library.json

# 预先创建持久化数据目录
RUN mkdir -p /app/src/api/data /app/src/api/logs /app/src/api/backups

# 入口脚本赋予可执行权限
RUN chmod +x /app/src/api/deploy/docker-entrypoint.sh

ARG ASTRA_EDITION=gate
ARG ASTRA_SITE_URL="https://gate.astraquant.top"
ARG ASTRA_REPO_URL=""
ARG ASTRA_STRICT_PROMO_MODE=0
ARG ASTRA_BUILD_REVISION=""
ENV ASTRA_EDITION=${ASTRA_EDITION} \
    ASTRA_SITE_URL=${ASTRA_SITE_URL} \
    ASTRA_REPO_URL=${ASTRA_REPO_URL} \
    ASTRA_STRICT_PROMO_MODE=${ASTRA_STRICT_PROMO_MODE}
LABEL org.opencontainers.image.revision=${ASTRA_BUILD_REVISION} \
      org.astraquant.edition=${ASTRA_EDITION}
RUN printf '%s\n' "$ASTRA_BUILD_REVISION" > /app/.astra-revision

# 暴露 FastAPI 控制面端口
EXPOSE 8080

ENTRYPOINT ["/app/src/api/deploy/docker-entrypoint.sh"]
CMD ["backend"]
