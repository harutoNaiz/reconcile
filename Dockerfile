FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY reconcile ./reconcile
RUN pip install --no-cache-dir ".[service]"
RUN useradd --create-home app
USER app
EXPOSE 8000
# Cloud Run and Render inject PORT; locally (docker compose) it is unset and the old default 8000 applies.
CMD ["sh", "-c", "exec uvicorn reconcile.service:app --host 0.0.0.0 --port ${PORT:-8000}"]
