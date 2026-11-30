FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/code

WORKDIR /code

# Dependencies first so editing app code does not reinstall them.
# Dev deps (pytest) stay in the image so judges can run the tests.
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements-dev.txt

# Build-time import smoke: fail the build, not the first request.
RUN python -c "import fastapi, uvicorn, apscheduler, httpx, pydantic_settings, PIL, rapidfuzz, jellyfish, presidio_analyzer; from zoneinfo import ZoneInfo; ZoneInfo('Asia/Kolkata'); print('imports ok')"

# Non-root user; the runtime dir must exist and be owned by it before any volume mounts there.
RUN useradd --uid 1000 --create-home nadi \
    && mkdir -p /code/data/runtime \
    && chown -R nadi:nadi /code/data/runtime

# Copy only named paths (never the whole context) so .env can never enter a layer.
COPY app/ app/
COPY data/ data/
COPY scripts/ scripts/
COPY tests/ tests/
COPY pytest.ini pytest.ini
# Only these named root files are copied, so the local secrets file can never enter a layer; the tests read them.
COPY README.md CLAIMS.md .env.example docker-compose.yml ./

USER nadi
EXPOSE 8000

# Exactly one worker is required: the scheduler and the event bus are in-process,
# so a second worker would ring every call twice.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
