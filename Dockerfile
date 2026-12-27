# ---- build: the Python packages, in a folder of their own ----
FROM python:3.15-slim-trixie AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY requirements.txt .
RUN python -m venv --without-pip /venv \
 && pip --python /venv/bin/python install --require-hashes -r requirements.txt

# ---- the image itself ----
FROM python:3.15-slim-trixie
LABEL org.opencontainers.image.title="Doorbell" \
      org.opencontainers.image.description="Rings Google Cast speakers from a webhook, then puts them back as they were" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/TRENX-TB/Unifi-doorbell-GH" \
      net.unraid.docker.webui="http://[IP]:[PORT:24727]/" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/TRENX-TB/Unifi-doorbell-GH/main/static/icons/unraid.png"
# The app never needs pip, and the packages bundled inside it would only add weaknesses to the image
RUN python -m pip uninstall --yes --root-user-action=ignore pip \
 && groupadd --gid 1000 app \
 && useradd --uid 1000 --gid app --no-create-home --home-dir /app --shell /usr/sbin/nologin app \
 && install -d -o app -g app /app/data
ENV PATH="/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/app/data
COPY --from=build /venv /venv
WORKDIR /app
COPY main.py LICENSE THIRD_PARTY.md ./
COPY static ./static
# not root. On Unraid the template starts it as 99:100, the owner of app data there
USER 1000:1000
EXPOSE 24727
# 503 means "no speaker online": the server itself is fine then
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import http.client, os, sys; c = http.client.HTTPConnection('127.0.0.1', int(os.environ.get('PORT') or 24727), timeout=4); c.request('GET', '/health'); sys.exit(c.getresponse().status not in (200, 503))"]
CMD ["python", "main.py"]
