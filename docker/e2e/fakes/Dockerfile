FROM python:3.12-slim
WORKDIR /app
COPY server.py .
COPY definitions/ definitions/
EXPOSE 8000
CMD ["python", "-u", "server.py"]
