FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py schema.sql ./

ENV AUTH_DB_PATH=/data/authorization.db
VOLUME ["/data"]

EXPOSE 8001
CMD ["gunicorn", "--bind", "0.0.0.0:8001", "--workers", "1", "app:app"]
