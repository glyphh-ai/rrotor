# Run it

[Docs](../README.md) › Getting started

A local rrotor is one container on your machine, answering on `127.0.0.1:7777` to one bearer, the local token. It
is the quickest way to try it. A rrotor other machines reach, at its own HTTPS address, is
[self-hosting](../self-hosting/README.md).

## What you need

Docker (Docker Desktop, OrbStack, or Docker Engine on Linux), `openssl` and `curl`. The image is for amd64 and
arm64.

## Start it

Make a token, and hand the container its SHA-256. rrotor never holds the token itself.

```sh
TOKEN=$(openssl rand -hex 32)
echo "$TOKEN"                     # keep it: it is the only way in

docker run -d --name rrotor --restart unless-stopped \
  --read-only --tmpfs /tmp:exec,mode=1777 -v rrotor-data:/data \
  -p 127.0.0.1:7777:7777 \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  -e RROTOR_LOCAL_TOKEN_SHA256="$(printf %s "$TOKEN" | openssl dgst -sha256 -r | cut -d' ' -f1)" \
  ghcr.io/glyphh-ai/rrotor:latest
```

- **The three `--security-opt` settings** let rrotor build a sandbox for each run from inside a container
  (bubblewrap needs to make namespaces and mount a fresh `/proc`). Nothing is privileged: no `--privileged`, no added
  capabilities, no host network. Why each is needed:
  [the container's privileges](../self-hosting/README.md#the-containers-privileges-and-why). On Ubuntu 23.10 and
  later the host also needs `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`.
- **`-v rrotor-data:/data`** is everything it keeps: programs, runs, secrets, the graph, Ada models, the audit log
  ([the data volume](../reference/data-volume.md)). The root filesystem is read-only.
- **`-p 127.0.0.1:7777:7777`** publishes it on loopback only. A local rrotor refuses any other `Host`.
- **`:latest`** follows the main branch. Pin a version tag once you depend on it.

To build the image from this repository instead of pulling it:

```sh
docker build -f image/Dockerfile --target base -t rrotor:local .
```

and use `rrotor:local` as the image above. The build downloads the vendors' agent CLIs, so the first one takes a
while.

## Check it

```sh
curl -s http://127.0.0.1:7777/healthz
# {"ok": true}

curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:7777/v1/health
```

The second answer names the version, the mode (`local`), the link (`off`: it calls nobody) and each layer of the
sandbox. `"sandbox": {"ready": true, ...}` means runs can start. If a layer is not ready, its `detail` says why, and
rrotor refuses runs (`E_SANDBOX_UNAVAILABLE`) rather than run them outside a sandbox.

```sh
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:7777/v1/programs
```

lists what is deployed. A new rrotor already holds the CLIs its image carries
([built-in CLIs](../concepts/clis.md#built-in-clis)) and one built-in program.

## The token

- The token is any long random string. rrotor is given only its SHA-256 (`RROTOR_LOCAL_TOKEN_SHA256`, 64 lowercase
  hex digits) and compares in constant time.
- To change it, remove the container and start it again with the new hash. The volume, and so everything deployed,
  stays: `docker rm -f rrotor`, then the `docker run` above.
- For the `glyphh` SDK and the `glyphh` command, the key is `glyphh_ak_` followed by the token
  ([the Ada SDK](../building/ada-sdk.md)).

## Stop it, remove it

```sh
docker stop rrotor               # a run in flight does not survive a stop
docker rm -f rrotor              # the container; the volume stays
docker volume rm rrotor-data     # everything it kept
```

## Next

- [Deploy a first program](first-program.md)
- [Connect an MCP client](connect-mcp.md)
- [Make an Ada model](../building/ada-sdk.md)
