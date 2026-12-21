FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl bzip2 ca-certificates && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi==0.116.1 uvicorn[standard]==0.35.0 numpy==2.2.6 sherpa-onnx==1.13.8
RUN mkdir -p /models && curl -fsSL --retry 3 -o /tmp/model.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-t-one-russian-2025-09-08.tar.bz2 && tar -xjf /tmp/model.tar.bz2 -C /models && mv /models/sherpa-onnx-streaming-t-one-russian-2025-09-08 /models/t-one && rm /tmp/model.tar.bz2
COPY live_asr/server.py /app/server.py
EXPOSE 8081
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8081", "--workers", "1"]
