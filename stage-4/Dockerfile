FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080 EXPOSURE_DATA=/data
RUN install -d -o 10001 -g 10001 /data
COPY validation.py versions.py dependencies.py history.py temporal.py retroactive.py fleet.py journal.py service.py policy.py planner.py server.py ./
COPY dashboard/ ./dashboard/
USER 10001:10001
EXPOSE 8080
CMD ["python", "server.py"]
