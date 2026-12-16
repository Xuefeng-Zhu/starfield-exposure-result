FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY app.py logic.py store.py ./

EXPOSE 8080
CMD ["python3", "app.py"]
