FROM python:3.12-slim
WORKDIR /service
COPY *.py dashboard.html ./
RUN mkdir /data && chown nobody /data
USER nobody
CMD ["python", "-B", "server.py"]
