FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml ./
COPY genedoc ./genedoc
COPY demo ./demo
RUN uv pip install --system -e .
ENV GENEDOC_DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "genedoc.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "/app/genedoc"]
