FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY libs/contracts /app/libs/contracts
COPY services/api /app/services/api

RUN pip install --no-cache-dir /app/libs/contracts /app/services/api

EXPOSE 8000

CMD ["uvicorn", "focus_shield_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
