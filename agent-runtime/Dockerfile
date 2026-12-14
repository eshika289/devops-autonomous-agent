FROM python:3.12-slim

WORKDIR /app

COPY agent-runtime/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY agent-runtime/__init__.py \
	agent-runtime/__main__.py \
	agent-runtime/main.py \
	agent-runtime/state.py \
	agent-runtime/utils.py \
	agent-runtime/workflow.py \
	./agent_runtime/
COPY agent-runtime/agents ./agent_runtime/agents

ENTRYPOINT ["python", "-m", "agent_runtime"]
