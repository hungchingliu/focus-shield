FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY libs/contracts /app/libs/contracts
COPY services/generator /app/services/generator

RUN pip install --no-cache-dir /app/libs/contracts /app/services/generator

ENTRYPOINT ["focus-shield-generate"]
