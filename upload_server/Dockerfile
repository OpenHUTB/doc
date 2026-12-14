FROM python:3.11-slim

WORKDIR /app
COPY server.py scoring.py ./

# 容器内需要监听 0.0.0.0 才能被外部访问
ENV ILAB_BIND=0.0.0.0
ENV PORT=5000
EXPOSE 5000

CMD ["python", "server.py"]
