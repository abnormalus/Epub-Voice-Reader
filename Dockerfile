FROM python:3.12-slim
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt
COPY LICENSE auth.py host_settings.py reader_server.py player.py kokoro_test.py library.py reader_state.py /app/
COPY templates /app/templates
COPY static /app/static
EXPOSE 8080
ENTRYPOINT ["python", "/app/reader_server.py", "--container", "--no-browser"]
