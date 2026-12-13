FROM python:3.12-slim

WORKDIR /app

COPY jira/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY jira/server.py ./server.py

EXPOSE 8000
CMD ["python", "server.py"]