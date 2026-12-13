FROM python:3.13-slim

# HOME points to /tmp, the only writable place of the container: the voice
# program wants a home folder.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp

# The service never needs root: it gets its own account without a shell. Its
# number is fixed so that the journal folder on the host can be given to it
# (chown 10001), and /logs exists for the case where no folder is mounted.
RUN groupadd --gid 10001 pipelette \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin pipelette \
    && install -d -o pipelette -g pipelette /logs \
    && install -d /voices

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# "voice" adds Piper, the synthetic voice of the calls.
RUN pip install ".[voice]"

USER pipelette
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

# --factory: uvicorn calls create_app(), which reads the settings at startup
# and stops with a clear message if one of them is invalid.
CMD ["uvicorn", "pipelette.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
