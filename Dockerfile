FROM python:3.12-alpine AS native-build
RUN apk add --no-cache g++ sqlite-dev zlib-dev
WORKDIR /build
COPY imdb_native.cpp .
RUN g++ -std=c++17 -O3 -DNDEBUG -Wall -Wextra imdb_native.cpp -o imdb-native -lsqlite3 -lz && strip imdb-native

FROM python:3.12-alpine
RUN apk add --no-cache libstdc++ sqlite-libs zlib
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY bridge.py episode_ratings.py imdb_index_builder.py refresh_scheduler.py dashboard.py source_config.py identity_shadow.py identity_worker.py identity_snapshot.py identity_runtime.py provider_ratings.py runtime_config.py /app/
COPY web/ /app/web/
COPY --from=native-build /build/imdb-native /app/imdb-native
USER 65534:65534
CMD ["python", "-B", "/app/bridge.py"]
