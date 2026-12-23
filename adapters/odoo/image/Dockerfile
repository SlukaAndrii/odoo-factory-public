# Agent image: the official Odoo 19 image (pinned by digest), plus git, Claude Code and lint.
# Build: sudo docker build --network host -t odoo-factory-agent:19.0 adapters/odoo/image
FROM odoo@sha256:a627eda6b4154eead21c4fca55f84f1671d870ca111aa57f93ca305861bc4613

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends git nodejs npm postgresql-client ripgrep \
    && npm install -g @anthropic-ai/claude-code@2.1.326 \
    && pip3 install --no-cache-dir --break-system-packages ruff==0.8.6 \
    && rm -rf /var/lib/apt/lists/* /root/.npm \
    && mkdir -p /home/agent /work && chmod 1777 /home/agent /work

ENV HOME=/home/agent
WORKDIR /work
