FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Keep the runtime image independent of development and desktop-client files.
COPY VERSION alembic.ini audio_size_backfill.py ./
COPY app/ ./app/
COPY migrations/ ./migrations/
RUN mkdir -p /app/data /app/uploads
ARG APP_VERSION=""
ARG VCS_REF=""
ENV APP_VERSION=${APP_VERSION}
LABEL org.opencontainers.image.title="CallMind" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}"
EXPOSE 8000
CMD ["sh","-c","alembic upgrade head && python -c 'import app.main' && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
