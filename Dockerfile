# FURSAH backend image. Build from fursah-starter/:
#   docker build -t fursah-api .
#   docker run -p 8000:8000 --env-file backend/.env fursah-api
#
# The layout mirrors the repo (backend/ next to data/) because config.py
# finds the project root three folders above itself and reads data/ from there.
FROM python:3.12-slim

WORKDIR /srv/fursah/backend

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY data /srv/fursah/data

# Build the deterministic, cached opportunity store into the image from the
# committed raw dataset so deploys do not depend on writable runtime storage.
RUN python -m app.data.prepare

# Render sets PORT; 8000 is the local default.
ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
