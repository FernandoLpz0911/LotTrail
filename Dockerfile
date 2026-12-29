FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ backend/
COPY fixtures/ fixtures/
COPY --from=frontend /app/frontend/dist frontend/dist

RUN useradd --create-home app && mkdir data && chown app data
USER app

# Saved Granite answers, so the demo needs no credentials.
ENV MOCK_GRANITE=1 DATA_DIR=/app/data PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port $PORT"]
