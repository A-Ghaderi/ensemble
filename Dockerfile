# The Ensemble server. Data lives in the /data volume; configure with ENSEMBLE_* variables (docs/DEPLOYMENT.md).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ENSEMBLE_DB=/data/ensemble.db
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[server,semantic,github]" \
    && useradd -r -u 10001 ensemble && mkdir /data && chown ensemble /data
USER ensemble
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8787/api/v1/health',timeout=3)"
CMD ["ensemble", "serve", "--host", "0.0.0.0", "--port", "8787"]
