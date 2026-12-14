FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg curl unzip espeak-ng xvfb \
    && rm -rf /var/lib/apt/lists/*

# Install save-to-spotify CLI
RUN curl -fsSL https://saveto.spotify.com/install.sh | bash -s -- --dir /usr/local/bin --no-skills \
    || echo "save-to-spotify install script failed, will retry at runtime"

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Chromium + its system libraries for sources/browser_fetch.py. --with-deps
# runs apt itself; ~450MB, and only credentialed hosts that fail the cheap
# fetch ever launch it.
RUN playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

COPY config.py .
COPY app.py .
COPY models/ ./models/
COPY sources/ ./sources/
COPY pipeline/ ./pipeline/
COPY routes/ ./routes/
COPY templates/ ./templates/
COPY static/ ./static/
COPY tests/ ./tests/

RUN mkdir -p /app/data/episodes /app/data/scripts /app/data/covers /app/data/spotify-auth

# The display for headed Chromium comes from compose.yaml's `command` (Xvfb
# directly - xvfb-run needs xauth, which slim lacks). Without it the browser
# path falls back to headless, then fails open.
CMD ["python", "app.py"]
