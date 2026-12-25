# The base is pinned by digest. The digest was read from the registry on 2026-12-25.
FROM odoo:20.0@sha256:6db78f0b6876775dca62bd693b847e589b0c6b9c49ff5dea3a805c0f614d0655
USER root
# The official image has no Arabic font, and wkhtmltopdf embeds what it finds.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*
USER odoo
