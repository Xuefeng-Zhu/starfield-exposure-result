FROM python:3.12-slim
LABEL org.opencontainers.image.title="Exposure service, stage 4"
WORKDIR /service
COPY dashboard.html versions.py contract.py catalog.py timeline.py resolver.py fleet.py planner.py storage.py server.py ./
RUN mkdir /state && chown 65534:65534 /state
ENV DATABASE=/state/exposure.db PORT=8080 PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
CMD ["python", "server.py"]
