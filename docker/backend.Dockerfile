FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Shared libraries are required in addition to their Python wrappers.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libopenslide0 libvips42 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

FROM runtime AS dependencies
# openslide-python 1.3.1 builds a small C extension on Linux/Python 3.12.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt requirements-usigan.txt ./
ARG TORCH_VERSION=2.14.1
# Install from the CPU wheel index first, so Linux x86_64 does not pull CUDA.
RUN python -m pip install --no-cache-dir "torch==${TORCH_VERSION}" \
        --index-url https://download.pytorch.org/whl/cpu \
    && python -m pip install --no-cache-dir -r requirements.txt

FROM runtime
ENV PATH="/opt/venv/bin:$PATH"
COPY --from=dependencies /opt/venv /opt/venv
COPY backend/*.py ./backend/
COPY convert_tif.py THIRD_PARTY_NOTICES.md ./
RUN mkdir -p /app/backend/uploaded_wsi /app/models

EXPOSE 8001
# Task state is process-local. Multiple workers would see different task stores.
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
