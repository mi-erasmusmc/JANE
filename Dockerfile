FROM python:3.12-slim

WORKDIR /app
COPY packages/jane_core packages/jane_core
COPY packages/jane_server packages/jane_server
RUN pip install --no-cache-dir ./packages/jane_core ./packages/jane_server

# All settings come from environment variables; mount the index and log directories.
ENV JANE_INDEX_PATH=/data/index \
    JANE_LOG_DIR=/data/logs \
    JANE_HOST=0.0.0.0 \
    JANE_PORT=8000
EXPOSE 8000

# Single worker (small server). Deploy = replace the index in /data/index and restart.
CMD ["python", "-m", "jane_server"]
