FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY libs/contracts /app/libs/contracts
COPY services/etl-worker /app/services/etl-worker

RUN pip install --no-cache-dir /app/libs/contracts /app/services/etl-worker

EXPOSE 9101

CMD ["focus-shield-etl-worker"]
