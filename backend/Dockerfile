FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Download the embedding model (~80 MB) once, at build time, with retries, so it is baked into
# the image. Copied on its own so code changes don't trigger a new download. Never fails the build:
# if the network is down, the app starts with keyword-only search and retries on the next start.
COPY app/ai/embedding_model.py /tmp/embedding_model.py
RUN python /tmp/embedding_model.py
COPY app ./app
COPY eval ./eval
# Seed the database + index the knowledge base on start-up (idempotent), then serve.
CMD ["sh", "-c", "python -m app.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
