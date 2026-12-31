FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    IMAGE_STORAGE_DIR=/app/backend/storage/generated-images

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY alembic.ini /app/alembic.ini
COPY alembic /app/alembic
COPY algorithms /app/algorithms
COPY backend /app/backend

RUN addgroup --system yugen \
    && adduser --system --ingroup yugen yugen \
    && mkdir -p /app/backend/storage/generated-images \
    && chown -R yugen:yugen /app/backend/storage \
    && chmod -R 0755 /app/backend/storage

USER yugen

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
