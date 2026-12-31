FROM node:22-slim AS web-builder
WORKDIR /app/web
COPY web/package.json web/package-lock.json* ./
RUN npm install
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml README.md langgraph.json ./
COPY src/ ./src/
COPY examples/ ./examples/
COPY --from=web-builder /app/web/dist ./web/dist
RUN uv pip install --system ".[postgres]"

EXPOSE 8000
CMD ["atg", "serve", "--host", "0.0.0.0", "--port", "8000", "--demo"]
