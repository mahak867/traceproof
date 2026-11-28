FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt fastapi uvicorn threadpoolctl
COPY traceproof traceproof
COPY api api
COPY ui ui
ENV TRACEPROOF_AUDIT_PATH=/app/data/audit.jsonl
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
