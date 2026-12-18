FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY libs/contracts /app/libs/contracts
COPY services/stream-worker /app/services/stream-worker

RUN pip install --no-cache-dir /app/libs/contracts /app/services/stream-worker

EXPOSE 9102

CMD ["focus-shield-stream-worker"]
