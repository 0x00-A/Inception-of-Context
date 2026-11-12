FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt
ENV HF_HOME=/models HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
# Download once at build time; runtime embedding needs no network.
RUN HF_HUB_OFFLINE=0 python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"
COPY p2/requirements.txt /tmp/p2-requirements.txt
RUN pip install --no-cache-dir -r /tmp/p2-requirements.txt
COPY p1 ./p1
COPY p2 ./p2
CMD ["python", "-m", "p2.server", "/target", "--db", "/data/chroma", "--host", "0.0.0.0"]
