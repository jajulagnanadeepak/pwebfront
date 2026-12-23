# syntax=docker/dockerfile:1
# The image every build step runs in: Node.js, git and package managers, as user 1000.
# The worker builds it with BuildKit, once per Node.js version and per change to this folder:
#   docker buildx build --load --build-arg NODE_MAJOR=24 -t pweb-builder:node24-<hash> .
ARG NODE_MAJOR=24

# Build stage: fetch the package managers. Only the installed files leave this stage.
FROM node:${NODE_MAJOR}-slim AS tools
RUN npm install --global --no-audit --no-fund --prefix /opt/pm \
      pnpm@10 yarn@1 corepack@0 \
 && rm -rf /root/.npm

# Runtime stage: what builds run in.
FROM node:${NODE_MAJOR}-slim
RUN apt-get update \
 && apt-get install --yes --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=tools /opt/pm /opt/pm
COPY scripts/ /opt/pweb/
# Scripts are read-only, and no program keeps a setuid or setgid bit, so nothing in the image
# can gain privileges even if a container were started without no-new-privileges.
RUN chmod 0555 /opt/pweb /opt/pweb/* \
 && find / -xdev -type f -perm /6000 -exec chmod a-s {} + 2>/dev/null; \
    test -z "$(find / -xdev -type f -perm /6000 2>/dev/null)"
ENV PATH=/opt/pm/bin:$PATH \
    CI=1 \
    NO_COLOR=1 \
    FORCE_COLOR=0 \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    COREPACK_ENABLE_STRICT=0 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    NPM_CONFIG_AUDIT=false \
    NEXT_TELEMETRY_DISABLED=1 \
    NG_CLI_ANALYTICS=false \
    ASTRO_TELEMETRY_DISABLED=1 \
    GATSBY_TELEMETRY_DISABLED=1 \
    NUXT_TELEMETRY_DISABLED=1
LABEL pweb.builder="1"
USER 1000:1000
WORKDIR /workspace
ENTRYPOINT ["node", "/opt/pweb/step.mjs"]
