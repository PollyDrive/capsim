# Живой город. Собирать из корня проекта: docker build -f deploy/Dockerfile -t capsim-live .
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY deploy/requirements.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

# Только код и числа: ни настроек, ни секретов в образе нет
COPY capsim ./capsim
COPY config ./config

RUN useradd --uid 10001 --no-create-home capsim \
    && mkdir journals && chown capsim journals
USER capsim
VOLUME /app/journals

EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/healthz', timeout=4)"]

CMD ["python", "-m", "capsim.live", "--host", "0.0.0.0", "--behind-proxy", "--keep-journals", "20"]
