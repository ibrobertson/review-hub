# Stage 1: Build React + TypeScript frontend
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY frontend/ ./
RUN npm run build

# Stage 2: Python FastAPI + SQLite + Pillow + ffmpeg runtime
FROM python:3.12-slim
ARG VERSION=1.14.0
# Commit of kit/ recorded in downloaded kits (.kit-origin); optional
ARG KIT_COMMIT=unknown
LABEL org.opencontainers.image.title="Review Hub" \
      org.opencontainers.image.version="${VERSION}"

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
RUN rm -f ./backend/test_*.py
# The public starter kit, served as /kit.tar.gz (see kit/README.md)
COPY kit/ ./kit/
COPY --from=frontend /build/dist ./frontend/dist
# Gzipped copies of the text assets, served to browsers that accept gzip (see serve_asset)
RUN find ./frontend/dist/assets -type f \( -name '*.js' -o -name '*.css' -o -name '*.svg' -o -name '*.json' -o -name '*.wasm' \) \
      -size +1k -exec gzip -9 -k {} \;

ENV REVIEW_HUB_DATA=/data \
    REVIEW_HUB_STATIC=/app/frontend/dist \
    REVIEW_HUB_VERSION=${VERSION} \
    REVIEW_HUB_KIT_COMMIT=${KIT_COMMIT} \
    PYTHONUNBUFFERED=1

EXPOSE 8085
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8085/api/health || exit 1

WORKDIR /app/backend
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8085"]
