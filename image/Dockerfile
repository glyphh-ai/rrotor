# rrotor's image (docs/development/image-and-ci.md): the base, and on it the published image.
#   docker buildx build -f image/Dockerfile --target hosted -t ghcr.io/glyphh-ai/rrotor:<version> .

FROM debian:trixie-slim AS os
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv bubblewrap libseccomp2 util-linux git ca-certificates tini libstdc++6 tzdata redis-server \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node:22-trixie-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /usr/local/bin/uv

# The vendors' agent CLIs (Claude Code, Codex, Gemini, Cursor, Grok, Copilot), pinned in image/clis.json by version
# and the SHA-256 of each architecture's download, checked before anything is unpacked; each with its built-in
# manifest beside it, which rrotord deploys at boot (docs/concepts/clis.md). The Glyphh SDK (image/sdk.lock, hashed)
# under /usr/local/lib/rrotor-sdk, for every program and the built-in glyphh CLI.
FROM os AS clis
ARG TARGETARCH
COPY image/clis.json image/clis.py image/sdk.lock /tmp/
RUN uv pip install -q --no-cache --target /clis/usr/local/lib/rrotor-sdk --python /usr/bin/python3 \
      --require-hashes --only-binary :all: --no-deps -r /tmp/sdk.lock \
 && rm -rf /clis/usr/local/lib/rrotor-sdk/bin \
 && python3 /tmp/clis.py /tmp/clis.json /clis "${TARGETARCH}"

FROM os AS build
WORKDIR /src
COPY pyproject.toml uv.lock ./
# glyphh-kernel, vendored (vendor/glyphh-kernel/VENDORED.md): the lock names it by this path
COPY vendor ./vendor
RUN uv export --frozen --no-dev --no-emit-project --no-hashes -o /tmp/requirements.txt >/dev/null \
 && uv venv -q /opt/rrotord --python /usr/bin/python3 \
 && uv pip install -q --no-cache --python /opt/rrotord/bin/python -r /tmp/requirements.txt
COPY src ./src
RUN uv pip install -q --no-cache --no-deps --python /opt/rrotord/bin/python . \
 && /opt/rrotord/bin/python -c "import rrotord, rrotor"

FROM os AS base
ARG VERSION=dev
# The public key rrotor checks a part's signature with: Glyphh's release key, not a secret (it can also be set in the
# environment). The code itself carries no key.
ARG RELEASE_PUBLIC_KEY=
# The source label names the public repo (glyphh-ai/glyphh: the deploy files, SDKs and plugin), so the published
# package is listed there; rrotor's own repo stays private.
LABEL org.opencontainers.image.source="https://github.com/glyphh-ai/glyphh" \
      org.opencontainers.image.description="rrotor: Glyphh's per-person runtime (base)" \
      org.opencontainers.image.version="${VERSION}"
COPY --from=build /opt/rrotord /opt/rrotord
COPY --from=clis /clis/ /
# Glyphh's own program (programs/glyphh_swarm, which a server calls over the link), deployed at boot as a built-in
# after the CLIs (docs/concepts/projects.md): its code and manifest, not its tests.
COPY programs/glyphh_swarm/glyphh.json programs/glyphh_swarm/vendor.json programs/glyphh_swarm/program.py \
     programs/glyphh_swarm/swarm_turns.py programs/glyphh_swarm/terminal.py \
     /usr/local/lib/rrotor-programs/glyphh_swarm/
# review_guard screens every change a contributor proposes before the admin reads it (docs/concepts/reviews.md)
COPY programs/review_guard/glyphh.json programs/review_guard/vendor.json programs/review_guard/program.py \
     /usr/local/lib/rrotor-programs/review_guard/
RUN useradd --uid 10001 --user-group --create-home --home-dir /home/rrotor --shell /usr/sbin/nologin rrotor \
 && mkdir -p /data && chown rrotor:rrotor /data
ENV PATH=/opt/rrotord/bin:/usr/local/bin:/usr/bin:/bin \
    RROTOR_DATA=/data RROTOR_LOCAL_PORT=7777 PYTHONDONTWRITEBYTECODE=1 \
    RROTOR_RELEASE_PUBLIC_KEY=$RELEASE_PUBLIC_KEY
USER rrotor
VOLUME /data
EXPOSE 7777
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD ["/opt/rrotord/bin/python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:7777/healthz', timeout=2)"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["rrotord"]

# The published image, ghcr.io/glyphh-ai/rrotor (and Fly's registry for the hosted machines): the base, as one image
# for every rrotor. The environment decides which it is (RROTOR_MODE: local, the default; hosted, as the server
# provisions it; self, as the deploy packages run it). It carries no part
# (no /opt/parts-builtin to install at boot); a local rrotor installs one with POST /v1/parts.
FROM base AS hosted
LABEL org.opencontainers.image.description="rrotor: Glyphh's per-person runtime"

# The sandbox's own tests, run inside the base image (they need bwrap, Landlock and libseccomp): CI only.
FROM base AS sandbox-test
USER root
COPY pyproject.toml uv.lock /src/
COPY tests /src/tests
COPY examples /src/examples
COPY scripts /src/scripts
RUN uv pip install -q --no-cache --python /opt/rrotord/bin/python pytest pytest-asyncio \
 && mkdir -p /src/.data && chown -R rrotor:rrotor /src
USER rrotor
WORKDIR /src
CMD ["/opt/rrotord/bin/python", "-m", "pytest", "-m", "sandbox", "-o", "addopts=", "-p", "no:cacheprovider", "tests/sandbox"]
