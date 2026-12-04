FROM python:3.13-slim

WORKDIR /perf

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY locustfile.py perf_data.py locust.conf ./

# uid 1000 = mismo uid que sutuser del SUT: puede escribir sut.db y sus -wal/-shm
# en el volumen compartido (provisión de usuarios de carga).
RUN useradd --uid 1000 --create-home perf \
    && mkdir -p /perf/reports \
    && chown -R perf:perf /perf
USER perf

CMD ["locust"]
