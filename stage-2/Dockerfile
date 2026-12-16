FROM python:3.12-slim
ENV PORT=8080 DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY *.py ./
COPY dashboard ./dashboard
RUN mkdir -p /data && chown 65534:65534 /data
USER 65534:65534
CMD ["python", "server.py"]
