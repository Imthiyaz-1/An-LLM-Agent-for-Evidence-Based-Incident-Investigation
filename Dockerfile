FROM python:3.12-slim

WORKDIR /app
COPY storage.py faults.py service.py fault_control.py ./

ENV PYTHONUNBUFFERED=1
EXPOSE 8000 8001 8002
