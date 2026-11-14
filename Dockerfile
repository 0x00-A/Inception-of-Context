# syntax=docker/dockerfile:1.7
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt
ENV HF_HOME=/models HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
# Download once at build time; runtime embedding needs no network.
RUN HF_HUB_OFFLINE=0 python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"
COPY p1 ./p1
COPY p2 ./p2
COPY p3 ./p3
CMD ["python", "-m", "p2.server", "/target", "--db", "/data/chroma", "--host", "0.0.0.0"]
