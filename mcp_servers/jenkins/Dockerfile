FROM python:3.12-slim

WORKDIR /app

COPY jenkins/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY jenkins/server.py ./server.py

EXPOSE 8000
CMD ["python", "server.py"]
