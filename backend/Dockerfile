FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000 \
    ONNX_MODEL_DIR=/app/models/all-MiniLM-L6-v2/onnx

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN mkdir -p /app/models/all-MiniLM-L6-v2 \
    && python -c "import os, tarfile, urllib.request; url='https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz'; p='/tmp/onnx.tar.gz'; urllib.request.urlretrieve(url, p); tarfile.open(p, 'r:gz').extractall('/app/models/all-MiniLM-L6-v2', filter='data'); os.remove(p)" \
    && test -f /app/models/all-MiniLM-L6-v2/onnx/model.onnx \
    && test -f /app/models/all-MiniLM-L6-v2/onnx/tokenizer.json

COPY . .

RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 10000

CMD ["sh", "-c", "gunicorn app:app --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 2 --timeout 120"]
