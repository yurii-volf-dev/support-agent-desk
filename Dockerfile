FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --prefix=/install .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KB_DIR=/app/docs/kb \
    EVAL_RESULTS_DIR=/app/evals/results \
    GOLDEN_SET_PATH=/app/evals/golden_set.jsonl \
    HUMAN_AUDIT_PATH=/app/evals/human_audit_20.jsonl

RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

WORKDIR /app
COPY --from=builder /install /usr/local
COPY docs ./docs
COPY evals ./evals
COPY src/support_desk/static ./src/support_desk/static

RUN mkdir -p /app/evals/results /app/data && chown -R appuser:appgroup /app

USER appuser
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)" || exit 1

CMD ["uvicorn", "support_desk.app:app", "--host", "0.0.0.0", "--port", "8080"]
