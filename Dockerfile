FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

RUN pip install --no-cache-dir "uv==0.12.12"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY share ./share
# Skills are served over MCP and shipped with the publish command.
COPY .agents ./.agents

RUN useradd --system --uid 10001 --create-home share \
    && mkdir -p /data \
    && chown -R share:share /data /app
USER share

RUN --network=none --mount=type=bind,source=deploy/smoke.py,target=/tmp/smoke.py PYTHONPATH=/app python /tmp/smoke.py

EXPOSE 8000

CMD ["gunicorn", "-b", "0.0.0.0:8000", "-w", "2", "--threads", "4", \
     "--error-logfile", "-", "share.wsgi:app"]
