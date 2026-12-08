FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY reconcile ./reconcile
RUN pip install --no-cache-dir ".[service]"
RUN useradd --create-home app
USER app
EXPOSE 8000
CMD ["uvicorn", "reconcile.service:app", "--host", "0.0.0.0", "--port", "8000"]
