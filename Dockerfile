FROM python:3.12-slim
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir kokoro-onnx==0.6.1 soundfile==0.14.0 flask==3.1.2
COPY LICENSE player.py kokoro_test.py library.py reader_state.py /app/
COPY templates /app/templates
COPY static /app/static
EXPOSE 8080
ENTRYPOINT ["python", "/app/player.py"]
