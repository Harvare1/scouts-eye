# syntax=docker/dockerfile:1
FROM python:3.15.3-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --gid 10001 andrablicken \
    && useradd --uid 10001 --gid andrablicken --create-home andrablicken

COPY requirements.txt .
RUN --mount=type=secret,id=proxy_ca,required=false \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi && \
    python -m pip install --no-cache-dir --upgrade pip==26.3.1 && \
    python -m pip install --no-cache-dir --only-binary=:all: --requirement requirements.txt && \
    python -m pip check

COPY *.py ./
COPY fonts/ ./fonts/
COPY static/ ./static/
COPY templates/ ./templates/
RUN install -d -o andrablicken -g andrablicken -m 0700 /app/data

USER andrablicken
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
