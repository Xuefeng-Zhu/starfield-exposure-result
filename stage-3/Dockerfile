FROM python:3.12-slim
WORKDIR /app
COPY *.py dashboard.html ./
ENV PYTHONDONTWRITEBYTECODE=1 PORT=8080
CMD ["python", "server.py"]
