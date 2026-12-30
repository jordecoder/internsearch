FROM prom/prometheus:v3.17.0 AS prometheus

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# backfill.py uses promtool to write history that Prometheus can load.
COPY --from=prometheus /bin/promtool /usr/local/bin/promtool
WORKDIR /app
COPY exporter/*.py ./
COPY baseline ./baseline
# Same user as the Prometheus image, so both can write the shared data volume.
RUN mkdir /data /prometheus && chown 65534:65534 /data /prometheus
USER 65534:65534
EXPOSE 9108
CMD ["python", "exporter.py"]
