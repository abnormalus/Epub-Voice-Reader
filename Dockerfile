FROM python:3.12-slim
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir kokoro-onnx==0.6.1 soundfile==0.14.0 flask==3.1.2 authlib==1.9.11 requests==2.34.2 gunicorn==27.0.1
COPY LICENSE auth.py player.py kokoro_test.py library.py reader_state.py /app/
COPY templates /app/templates
COPY static /app/static
EXPOSE 8080
ENTRYPOINT ["gunicorn", "--bind=0.0.0.0:8080", "--workers=1", "--threads=4", "--timeout=120", "player:app"]
