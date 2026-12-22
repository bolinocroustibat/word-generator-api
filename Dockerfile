# Use official uv image with Python 3.14 with uv preinstalled
# (alpine is smaller, but longer to build and less compatible)
# https://docs.astral.sh/uv/guides/integration/docker/
FROM ghcr.io/astral-sh/uv:python3.14-trixie-slim

# Python environment variables:
# PYTHONDONTWRITEBYTECODE=1: Prevents Python from writing .pyc files (speeds up development and reduces container size)
# PYTHONUNBUFFERED=1: Prevents Python from buffering stdout/stderr (ensures log messages are output immediately)
# UV_NO_DEV=1: Leaves development dependencies out of the image
# SITE_PACKAGES: Where the models are unzipped, follows the Python version of the image
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_DEV=1 \
    SITE_PACKAGES=/app/.venv/lib/python3.14/site-packages

# Copy the project into the image
ADD . /app

# Set work directory and install dependencies in a new environment
WORKDIR /app
RUN chmod +x /app/scripts/cron-entrypoint.sh
# Sync the project, asserting the lockfile is up to date
RUN uv sync --locked

# Install required packages and download language models
RUN apt-get update && \
    # Install temporary packages (wget and unzip) needed for downloads
    apt-get install -y --no-install-recommends wget unzip cron && \
    # Download and install French spaCy model
    wget https://github.com/explosion/spacy-models/releases/download/fr_core_news_sm-3.8.0/fr_core_news_sm-3.8.0-py3-none-any.whl -P /tmp && \
    unzip /tmp/fr_core_news_sm-3.8.0-py3-none-any.whl -d $SITE_PACKAGES && \
    # Download NLTK data using uv
    uv run python -m nltk.downloader averaged_perceptron_tagger_eng punkt_tab && \
    # Download and set up spacy-lefff model files
    mkdir -p $SITE_PACKAGES/spacy_lefff/data/tagger/models/fr && \
    wget https://github.com/sammous/spacy-lefff-model/releases/download/v0.1.1/model.tar.gz -P /tmp && \
    tar -xzf /tmp/model.tar.gz -C /tmp && \
    cp -r /tmp/models/fr/* $SITE_PACKAGES/spacy_lefff/data/tagger/models/fr/ && \
    chmod -R 777 $SITE_PACKAGES/spacy_lefff/data && \
    # Cleanup temporary files and packages
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* /tmp/* && \
    apt-get purge -y wget unzip && \
    apt-get autoremove -y

# Port configuration:
# EXPOSE documents which port the application uses (purely informational)
EXPOSE 8000

# App version, set by CI from the git tag
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

# Start the application using gunicorn
CMD ["uv", "run", "gunicorn", "--workers", "1", "--worker-class", "uvicorn.workers.UvicornWorker", "--max-requests", "1000", "--max-requests-jitter", "50", "api:app", "--bind", "0.0.0.0:8000"]
