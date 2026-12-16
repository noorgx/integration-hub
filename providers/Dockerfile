FROM python:3.13-slim
RUN pip install --no-cache-dir fastapi==0.168.1 "uvicorn[standard]==0.58.0" httpx==0.29.0
WORKDIR /app
COPY app.py .
USER 10001
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9000"]
