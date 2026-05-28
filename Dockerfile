FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY . /app

RUN if [ -f /app/deploy/hermes-agent-requirements.txt ]; then \
      python -m pip install --no-cache-dir -r /app/deploy/hermes-agent-requirements.txt; \
    fi

RUN mkdir -p /data/app_data /data/ui_data /data/backups

EXPOSE 8787

CMD ["python", "ui/server.py"]
