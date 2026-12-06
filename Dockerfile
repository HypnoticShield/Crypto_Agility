# Multi-stage Dockerfile for Crypto-Agility Orchestrator
FROM python:3.11-slim AS base

# Prevent Python from writing .pyc and buffer stdout
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Optional RL planner (M10): docker build --build-arg WITH_RL=true .
ARG WITH_RL=false
COPY requirements-rl.txt .
RUN if [ "$WITH_RL" = "true" ]; then pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir -r requirements-rl.txt; fi

# Copy application source code
COPY src/ /app/src/
COPY config/ /app/config/
COPY models/ /app/models/

# Expose FastAPI port
EXPOSE 8000

# Health check using the /health endpoint
HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Run FastAPI server
CMD ["uvicorn", "crypto_agility.main:app", "--host", "0.0.0.0", "--port", "8000"]
