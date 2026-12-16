FROM python:3.12-alpine
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY bridge.py episode_ratings.py imdb_index_builder.py refresh_scheduler.py /app/
USER 65534:65534
CMD ["python", "-B", "/app/bridge.py"]
