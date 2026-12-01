FROM python:3.12-slim-bookworm
ARG CODE_REVISION
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/scripts
ENV BATCH_V3_CODE_REVISION=${CODE_REVISION}
ENV BATCH_V3_STATE_ROOT=/var/lib/isegye-batch-v3
ENV BATCH_V3_CONFIG=/etc/isegye-batch-v3/trial.json
ENV BATCH_V3_DEPLOYMENT=/etc/isegye-batch-v3/deployment.json
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
WORKDIR /app
COPY deploy/batch-v3/requirements.txt /tmp/batch-v3-requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/batch-v3-requirements.txt \
    && python -m playwright install --with-deps chromium \
    && useradd --uid 10001 --create-home batchv3 \
    && mkdir -p /var/lib/isegye-batch-v3 \
    && chown batchv3:batchv3 /var/lib/isegye-batch-v3
COPY scripts /app/scripts
COPY catalog /app/catalog
COPY schedule /app/schedule
COPY albums /app/albums
COPY playground /app/playground
COPY visuals /app/visuals
COPY deploy/batch-v3/requirements.txt /app/deploy/batch-v3/requirements.txt
USER batchv3
ENTRYPOINT ["python", "-m", "batch_v3"]
CMD ["run"]
