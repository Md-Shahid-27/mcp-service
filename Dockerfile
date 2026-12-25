FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir 'mcp>=1.12,<2' && mkdir /work
COPY storage.py server.py ./
USER 10001:10001
ENTRYPOINT ["python","server.py"]
