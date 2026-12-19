FROM python:3.12-slim
WORKDIR /app
COPY *.py ./
ENV PORT=8080 PYTHONDONTWRITEBYTECODE=1
CMD ["python", "server.py"]
