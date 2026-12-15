# Single-container demo image: Postgres+pgvector, Redis, FastAPI, RQ worker and Next.js
# in one container on port 7860 (Hugging Face Spaces, or any host that runs one Docker image).
# Build from the repository root:  docker build -f deploy/huggingface/Dockerfile -t careguide-demo .
FROM node:20-bookworm-slim AS web
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ENV NEXT_PUBLIC_API_URL=same-origin API_PROXY_TARGET=http://127.0.0.1:8000 NEXT_TELEMETRY_DISABLED=1
RUN npm run build && npm prune --omit=dev

FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/opt/models TOKENIZERS_PARALLELISM=false \
    DEBIAN_FRONTEND=noninteractive
# Debian trixie ships Postgres 17 with pgvector, so no extra apt repository is needed.
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
      postgresql-17 postgresql-17-pgvector redis-server tesseract-ocr tesseract-ocr-eng poppler-utils \
      fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
COPY --from=web /usr/local/bin/node /usr/local/bin/node

WORKDIR /app/backend
RUN pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"
COPY backend/ ./
COPY --from=web /app /app/frontend
COPY samples/files /app/samples/files
COPY deploy/huggingface/start.sh /app/start.sh

# Spaces run the container as uid 1000; everything writable lives under /tmp.
RUN useradd -m -u 1000 user 2>/dev/null || true; chmod +x /app/start.sh
ENV HF_HUB_OFFLINE=1 STORAGE_DIR=/tmp/storage JOB_MODE=rq \
    DATABASE_URL=postgresql+psycopg://careguide@127.0.0.1:5432/careguide REDIS_URL=redis://127.0.0.1:6379/0 \
    PATH=/usr/lib/postgresql/17/bin:$PATH
USER 1000
EXPOSE 7860
CMD ["/app/start.sh"]
