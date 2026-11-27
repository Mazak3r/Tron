FROM python:3.11-slim

# Prevent Python from writing .pyc files and buffering stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install system deps (needed for some packages; adjust if not required)
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        ca-certificates \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps first for better layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the project
COPY . .

# Create a non-root user for safety
RUN useradd -m -u 1000 tron && chown -R tron:tron /app
USER tron

# Make the runner executable (in case it isn't)
RUN chmod +x run_tron.sh || true

# Use the runner script (adjust if you prefer tron_app.py directly)
CMD ["./run_tron.sh"]
