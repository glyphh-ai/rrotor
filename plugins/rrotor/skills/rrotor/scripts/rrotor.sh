#!/bin/sh
# Install, start, check and connect a rrotor on this machine: the open source runtime (github.com/glyphh-ai/rrotor)
# that hosts your programs, CLIs and apps, in a container, its API on this machine's loopback only, at the port you
# name. It also connects, checks and deploys to a rrotor you host elsewhere. Used by the rrotor plugin's rrotor
# skill; runs by hand too.
#
#   rrotor.sh install --port PORT [--image IMAGE|pinned] [--runtime auto|container|orbstack|docker]
#                                # no default port: say one (kept for the next install and update); writes the address
#                                # to ~/.glyphh/rrotor/url, prints RROTOR_URL=<address>, adds its /mcp to Claude Code
#   rrotor.sh connect            # adds rrotor's /mcp to Claude Code (user scope) at the address below
#   rrotor.sh update             # the rrotor release this plugin pins: pulled, the container made again on its volume
#   rrotor.sh status | start | stop
#   rrotor.sh deploy FOLDER [COMMIT]   # a program's folder at a commit (HEAD), as a git bundle
#   rrotor.sh uninstall [--purge]      # the container; --purge also its volume (every program, run and secret), the
#                                      # token and the address
#   rrotor.sh mcp-command              # the `claude mcp add` line, to run by hand
#
# The address: RROTOR_URL in the environment, else the file `install` wrote, ~/.glyphh/rrotor/url. There is no
# default: with neither, a command that needs it says how to set it. The token: RROTOR_TOKEN in the environment, else
# ~/.glyphh/rrotor/token. For a rrotor hosted elsewhere set both (its token is one of its runtime keys); connect,
# status and deploy then work on it, and it is installed, started, stopped and updated where it runs.
#
# Where things are (GLYPHH_HOME moves ~/.glyphh): the container `glyphh-rrotor`, its named volume
# `glyphh-rrotor-data` (/data), the local token in ~/.glyphh/rrotor/token (0600, never printed; the container gets
# only its SHA-256), the address in ~/.glyphh/rrotor/url (0600), and the settings the container was made with in
# ~/.glyphh/rrotor/install.env. A command's answer is one JSON line, the last on stdout; exit 1 on a failure, with
# {"ok": false, "error": ...}. The container is given no server: it calls nobody.
set -eu

PINNED_VERSION="1.7.2"                  # the rrotor release this plugin release was made against (CI holds it equal to hooks/rrotor/rrotor.ts)
IMAGE_REPO="ghcr.io/glyphh-ai/rrotor"
NAME="glyphh-rrotor"
VOLUME="glyphh-rrotor-data"
INSIDE=7777                             # the port rrotor listens on inside the container, never the host's
LABEL_TOKEN="ai.glyphh.rrotor.local-token-sha256"
LABEL_IMAGE="ai.glyphh.rrotor.image"
HOME_DIR="${GLYPHH_HOME:-$HOME/.glyphh}/rrotor"
TOKEN_FILE="$HOME_DIR/token"
URL_FILE="$HOME_DIR/url"
SETTINGS="$HOME_DIR/install.env"

say() { printf '%s\n' "$1"; }
json_str() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\n'; }
fail() { say "{\"ok\": false, \"error\": \"$(json_str "$1")\"}"; exit 1; }

# --- settings kept between calls ------------------------------------------------------------------------------------

PORT=""                                     # the host port `install --port` was given; none until then
IMAGE_OVERRIDE=""                           # a developer's own image (--image); empty: the pinned release
CHOICE="${RROTOR_RUNTIME:-auto}"
if [ -f "$SETTINGS" ]; then
  # shellcheck disable=SC1090
  . "$SETTINGS"
fi
IMAGE=""

keep_settings() {
  mkdir -p "$HOME_DIR"
  umask 077
  printf 'PORT=%s\nIMAGE_OVERRIDE=%s\nCHOICE=%s\n' "$PORT" "$IMAGE_OVERRIDE" "$CHOICE" >"$SETTINGS"
}

# --- the address and the token: the environment, else the files; never a constant ------------------------------------

ADDRESS=""
FILE_TOKEN_ONLY=""                          # set by install and update: the container's token is the file's

HOW_ADDRESS="No rrotor address is set. For one on this machine: rrotor.sh install --port <port>. For one hosted elsewhere: export RROTOR_URL=<your rrotor's address> (and RROTOR_TOKEN=<its token>)."

local_address() { printf 'http://127.0.0.1:%s' "$PORT"; }

address() {
  # Sets ADDRESS from RROTOR_URL, else the file install wrote; fails, saying how to set it, with neither.
  ADDRESS="${RROTOR_URL:-}"
  if [ -z "$ADDRESS" ] && [ -s "$URL_FILE" ]; then ADDRESS="$(tr -d ' \n' <"$URL_FILE")"; fi
  ADDRESS="${ADDRESS%/}"
  [ -n "$ADDRESS" ] || fail "$HOW_ADDRESS"
  case "$ADDRESS" in
    http://* | https://*) ;;
    *) fail "The rrotor address is http(s)://host[:port], not $ADDRESS." ;;
  esac
}

keep_address() {
  mkdir -p "$HOME_DIR"
  chmod 700 "$HOME_DIR"
  umask 077
  printf '%s\n' "$ADDRESS" >"$URL_FILE"
  chmod 600 "$URL_FILE"
}

env_token() { [ -z "$FILE_TOKEN_ONLY" ] && [ -n "${RROTOR_TOKEN:-}" ]; }

have_token() { env_token || [ -s "$TOKEN_FILE" ]; }

bearer() {
  if env_token; then printf '%s' "$RROTOR_TOKEN"; else tr -d ' \n' <"$TOKEN_FILE"; fi
}

need_token() {
  have_token || fail "No rrotor token: set RROTOR_TOKEN, or keep it in $TOKEN_FILE (0600). install makes one for a rrotor on this machine."
}

# Whether the rrotor at ADDRESS is the container this script made here (not one hosted elsewhere).
is_here() { [ -n "$PORT" ] && [ "$ADDRESS" = "$(local_address)" ]; }

# --- which container runtime (Apple's container, then OrbStack, then Docker) -----------------------------------------

KIND=""
CLI=""

apple_container_fits() {
  [ "$(uname -s)" = "Darwin" ] || return 1
  [ "$(uname -m)" = "arm64" ] || return 1
  major="$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)"
  [ -n "$major" ] && [ "$major" -ge 26 ]
}

find_docker() {
  for p in "$(command -v docker 2>/dev/null || true)" /usr/local/bin/docker /opt/homebrew/bin/docker \
    "$HOME/.orbstack/bin/docker" /Applications/Docker.app/Contents/Resources/bin/docker; do
    if [ -n "$p" ] && [ -x "$p" ]; then
      printf '%s' "$p"
      return 0
    fi
  done
  return 1
}

try_container() {
  c="$(command -v container 2>/dev/null || echo /usr/local/bin/container)"
  [ -x "$c" ] && apple_container_fits && "$c" system status >/dev/null 2>&1 || return 1
  KIND=container
  CLI="$c"
}

try_orbstack() {
  d="$(find_docker)" || return 1
  "$d" --context orbstack info --format '{{.ServerVersion}}' >/dev/null 2>&1 || return 1
  KIND=orbstack
  CLI="$d --context orbstack"
}

try_docker() {
  d="$(find_docker)" || return 1
  "$d" info --format '{{.ServerVersion}}' >/dev/null 2>&1 || return 1
  KIND=docker
  CLI="$d"
}

find_runtime() {
  case "$CHOICE" in
    auto) try_container || try_orbstack || try_docker || true ;;
    container) try_container || true ;;
    orbstack) try_orbstack || true ;;
    docker) try_docker || true ;;
    *) fail "--runtime is auto, container, orbstack or docker." ;;
  esac
}

detect() {
  find_runtime
  [ -n "$KIND" ] && return 0
  if [ "$CHOICE" != auto ]; then
    fail "rrotor would run in $CHOICE, which is not running here. Start it, or use --runtime auto."
  elif apple_container_fits; then
    fail "rrotor needs a container runtime: install Apple's container (its signed installer from github.com/apple/container/releases, then: container system start), or OrbStack (orbstack.dev), or Docker Desktop; then install again."
  else
    fail "rrotor needs a container runtime: install and start Docker (docker.com) or OrbStack (orbstack.dev, on a Mac); then install again."
  fi
}

# --- the local token: made once, kept 0600; the container gets its SHA-256 only --------------------------------------

sha256() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 | cut -d' ' -f1; else sha256sum | cut -d' ' -f1; fi
}

token() {
  if [ ! -s "$TOKEN_FILE" ]; then
    mkdir -p "$HOME_DIR"
    chmod 700 "$HOME_DIR"
    umask 077
    if command -v openssl >/dev/null 2>&1; then
      openssl rand -hex 32 >"$TOKEN_FILE"
    else
      od -An -tx1 -N32 /dev/urandom | tr -d ' \n' >"$TOKEN_FILE"
      printf '\n' >>"$TOKEN_FILE"
    fi
    chmod 600 "$TOKEN_FILE"
  fi
  TOKEN_SHA="$(tr -d ' \n' <"$TOKEN_FILE" | sha256)"
}

# --- the container ---------------------------------------------------------------------------------------------------

found_state() {
  # "running|stopped|missing <token sha> <image>"
  out="$($CLI inspect "$NAME" 2>/dev/null || true)"
  if [ -z "$out" ] || [ "$out" = "[]" ]; then
    echo "missing - -"
    return
  fi
  if [ "$KIND" = container ]; then
    flat="$(printf '%s' "$out" | tr -d '\n ')"
    state=stopped
    printf '%s' "$flat" | grep -q '"status":"running"' && state=running
    sha="$(printf '%s' "$flat" | sed -n "s/.*\"$LABEL_TOKEN\":\"\([0-9a-f]*\)\".*/\1/p")"
    img="$(printf '%s' "$flat" | sed -n "s#.*\"$LABEL_IMAGE\":\"\([^\"]*\)\".*#\1#p")"
  else
    line="$($CLI inspect --format "{{.State.Running}} {{index .Config.Labels \"$LABEL_TOKEN\"}} {{index .Config.Labels \"$LABEL_IMAGE\"}}" "$NAME")"
    state=stopped
    [ "${line%% *}" = true ] && state=running
    rest="${line#* }"
    sha="${rest%% *}"
    img="${rest#* }"
  fi
  echo "$state ${sha:--} ${img:--}"
}

run_container() {
  # No RROTOR_SERVER is given: rrotor then calls nobody.
  envs="-e RROTOR_MODE=local -e RROTOR_HOST_PORT=$PORT -e RROTOR_LOCAL_TOKEN_SHA256=$TOKEN_SHA"
  labels="--label $LABEL_TOKEN=$TOKEN_SHA --label $LABEL_IMAGE=$IMAGE"
  publish="127.0.0.1:$PORT:$INSIDE"
  if [ "$KIND" = container ]; then
    # Apple's container: a VM per container, so none of Docker's sandbox options apply
    # shellcheck disable=SC2086
    $CLI run --detach --name "$NAME" --volume "$VOLUME:/data" --publish "$publish" $envs $labels "$IMAGE" >/dev/null
  else
    # bubblewrap (rrotor's program sandbox) makes namespaces and mounts /proc, which Docker's default seccomp
    # profile, AppArmor profile and masked paths refuse; rrotor's own seccomp filter and Landlock hold each run
    apparmor=""
    [ "$(uname -s)" = Linux ] && apparmor="--security-opt apparmor=unconfined"
    # shellcheck disable=SC2086
    $CLI run --detach --name "$NAME" --restart unless-stopped --read-only --tmpfs /tmp:exec,mode=1777 \
      --volume "$VOLUME:/data" --publish "$publish" \
      --security-opt seccomp=unconfined --security-opt systempaths=unconfined $apparmor \
      $envs $labels "$IMAGE" >/dev/null
  fi
}

remove_container() {
  if [ "$KIND" = container ]; then $CLI delete --force "$NAME" >/dev/null 2>&1 || true; else $CLI rm --force "$NAME" >/dev/null 2>&1 || true; fi
}

wait_up() {
  i=0
  while [ "$i" -lt 60 ]; do
    if curl -fsS --max-time 2 "$ADDRESS/healthz" >/dev/null 2>&1; then return 0; fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}

api() {
  # api METHOD PATH [BODY-FILE]: rrotor's answer; the token sent from a 0600 file, never on the command line
  method="$1"
  path="$2"
  if [ $# -ge 3 ]; then
    curl -sS --max-time 120 -X "$method" -H "@$HEADER" -H 'content-type: application/json' --data-binary "@$3" "$ADDRESS$path"
  else
    curl -sS --max-time 30 -X "$method" -H "@$HEADER" "$ADDRESS$path"
  fi
}

header_file() {
  HEADER="$(mktemp "${TMPDIR:-/tmp}/rrotor-header.XXXXXX")"
  chmod 600 "$HEADER"
  printf 'Authorization: Bearer %s\n' "$(bearer)" >"$HEADER"
  trap 'rm -f "$HEADER"' EXIT
}

json_field() { sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p" | head -n 1; }

userns_hint() {
  f=/proc/sys/kernel/apparmor_restrict_unprivileged_userns
  if [ -r "$f" ] && [ "$(cat "$f")" = 1 ]; then
    printf '%s' "This Linux host restricts unprivileged user namespaces, so the sandbox cannot start: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 (and keep it in /etc/sysctl.d/)."
  fi
}

mcp_command() {
  # The line to run by hand: the token named by where it is kept, never printed.
  if env_token; then
    printf "claude mcp add --transport http --scope user rrotor %s/mcp --header \"Authorization: Bearer \$RROTOR_TOKEN\"" "$ADDRESS"
  else
    printf "claude mcp add --transport http --scope user rrotor %s/mcp --header \"Authorization: Bearer \$(cat %s)\"" "$ADDRESS" "$TOKEN_FILE"
  fi
}

add_to_claude() {
  # rrotor's MCP server added to Claude Code (user scope) at ADDRESS; false where claude is missing or refuses.
  command -v claude >/dev/null 2>&1 || return 1
  claude mcp remove --scope user rrotor >/dev/null 2>&1 || true
  claude mcp add --transport http --scope user rrotor "$ADDRESS/mcp" --header "Authorization: Bearer $(bearer)" >/dev/null 2>&1
}

# --- commands --------------------------------------------------------------------------------------------------------

cmd_install() {
  was="$PORT"
  while [ $# -gt 0 ]; do
    [ $# -ge 2 ] || fail "$1 takes a value. install takes --port, --image and --runtime."
    case "$1" in
      --port) PORT="$2"; shift 2 ;;
      --image) IMAGE_OVERRIDE="$2"; shift 2 ;; # `--image pinned` goes back to the pinned release
      --runtime) CHOICE="$2"; shift 2 ;;
      *) fail "install takes --port, --image and --runtime." ;;
    esac
  done
  [ -n "$PORT" ] || fail "install --port <port>: say which port on this machine rrotor answers on; there is no default."
  case "$PORT" in *[!0-9]*) fail "--port is a number." ;; esac
  [ "$IMAGE_OVERRIDE" = pinned ] && IMAGE_OVERRIDE=""
  IMAGE="${IMAGE_OVERRIDE:-$IMAGE_REPO:$PINNED_VERSION}"
  command -v curl >/dev/null 2>&1 || fail "curl is needed."
  detect
  FILE_TOKEN_ONLY=1
  token
  keep_settings
  ADDRESS="$(local_address)"
  # shellcheck disable=SC2046
  set -- $(found_state)
  state="$1"
  if [ "$state" != missing ] && { [ "$2" != "$TOKEN_SHA" ] || [ "$3" != "$IMAGE" ] || [ "$was" != "$PORT" ]; }; then
    remove_container # another token, image or port: made again; the volume (programs, runs, secrets) stays
    state=missing
  fi
  if [ "$state" = missing ]; then
    if ! $CLI image pull "$IMAGE" >/dev/null 2>&1; then
      fail "Could not pull $IMAGE. Check the network and that the tag exists; a local build can be given with --image."
    fi
    run_container || fail "The container would not start: $($CLI logs "$NAME" 2>&1 | tail -n 3 | tr '\n' ' ')"
  elif [ "$state" = stopped ]; then
    $CLI start "$NAME" >/dev/null
  fi
  wait_up || fail "rrotor did not answer on $ADDRESS within a minute. Its log: $($CLI logs "$NAME" 2>&1 | tail -n 5 | tr '\n' ' ')"
  header_file
  health="$(api GET /v1/health)"
  printf '%s' "$health" | grep -q '"version"' || fail "rrotor answered, but not to its token: $health"
  ready=true
  printf '%s' "$health" | tr -d ' ' | grep -q '"ready":false' && ready=false
  keep_address
  connected=false
  add_to_claude && connected=true
  say "RROTOR_URL=$ADDRESS"
  say "{\"ok\": true, \"runtime\": \"$KIND\", \"image\": \"$(json_str "$IMAGE")\", \"url\": \"$ADDRESS\", \"mcp\": \"$ADDRESS/mcp\", \"url_file\": \"$(json_str "$URL_FILE")\", \"token_file\": \"$(json_str "$TOKEN_FILE")\", \"sandbox_ready\": $ready, \"hint\": \"$(json_str "$(userns_hint)")\", \"connected\": $connected, \"connect\": \"$(json_str "$(mcp_command)")\"}"
}

cmd_connect() {
  address
  need_token
  command -v claude >/dev/null 2>&1 || fail "The claude command is not on PATH. Run this yourself: $(mcp_command)"
  add_to_claude || fail "claude mcp add refused. Run this yourself: $(mcp_command)"
  say "{\"ok\": true, \"mcp\": \"rrotor\", \"url\": \"$ADDRESS/mcp\", \"scope\": \"user\", \"next\": \"Restart Claude Code (or run /mcp) to load rrotor's tools.\"}"
}

# Whether a running rrotor's version is a release before the pinned one (a dev build's odd version never is).
is_behind() {
  printf '%s' "$1" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || return 1
  [ "$1" != "$PINNED_VERSION" ] && [ "$(printf '%s\n%s\n' "$1" "$PINNED_VERSION" | sort -t. -k1,1n -k2,2n -k3,3n | head -n 1)" = "$1" ]
}

# The rrotor at the address: whether it answers, its version against the pinned release, and, when a container
# runtime is here, the container. One hosted elsewhere needs no runtime here.
cmd_status() {
  address
  find_runtime
  container=missing
  image="-"
  if [ -n "$KIND" ]; then
    # shellcheck disable=SC2046
    set -- $(found_state)
    container="$1"
    image="$3"
  fi
  up=false
  curl -fsS --max-time 2 "$ADDRESS/healthz" >/dev/null 2>&1 && up=true
  version=""
  if [ "$up" = true ] && have_token; then
    header_file
    version="$(api GET /v1/health | json_field version)"
  fi
  behind=false
  is_behind "$version" && behind=true
  here=false
  is_here && here=true
  say "{\"ok\": true, \"url\": \"$(json_str "$ADDRESS")\", \"answering\": $up, \"version\": \"$(json_str "$version")\", \"pinned\": \"$PINNED_VERSION\", \"update_available\": $behind, \"on_this_machine\": $here, \"runtime\": \"${KIND:-none}\", \"container\": \"$container\", \"image\": \"$(json_str "$image")\"}"
}

# The pinned release, pulled and run on the same volume, port and token: what `install` does once the pin moved,
# with a developer's `--image` override dropped (an update is to the release). Only the container this script made:
# a rrotor hosted elsewhere is updated where it runs.
cmd_update() {
  [ -n "$PORT" ] || fail "No rrotor was installed on this machine by this script (rrotor.sh install --port <port>). One hosted elsewhere is updated where it runs: pull $IMAGE_REPO:$PINNED_VERSION there."
  address
  is_here || fail "The rrotor at $ADDRESS is not the container on this machine: it is updated where it runs (pull $IMAGE_REPO:$PINNED_VERSION there)."
  detect
  FILE_TOKEN_ONLY=1
  # shellcheck disable=SC2046
  set -- $(found_state)
  before=""
  if [ "$1" = running ] && [ -s "$TOKEN_FILE" ]; then
    header_file
    before="$(api GET /v1/health | json_field version)"
  fi
  IMAGE_OVERRIDE=""
  out="$(cmd_install --image pinned)" || { say "$out" | tail -n 1; exit 1; }
  header_file
  after="$(api GET /v1/health | json_field version)"
  say "{\"ok\": true, \"from\": \"$(json_str "$before")\", \"to\": \"$(json_str "$after")\", \"image\": \"$IMAGE_REPO:$PINNED_VERSION\", \"url\": \"$ADDRESS\", \"note\": \"Claude Code loads rrotor's tools again at /mcp or its next start.\"}"
}

cmd_start() {
  [ -n "$PORT" ] || fail "No rrotor was installed on this machine: rrotor.sh install --port <port>."
  detect
  ADDRESS="$(local_address)"
  $CLI start "$NAME" >/dev/null 2>&1 || fail "No container $NAME: install first."
  wait_up || fail "rrotor did not answer on $ADDRESS within a minute."
  say "{\"ok\": true, \"container\": \"running\", \"url\": \"$ADDRESS\"}"
}

cmd_stop() {
  detect
  $CLI stop "$NAME" >/dev/null 2>&1 || fail "No running container $NAME."
  say "{\"ok\": true, \"container\": \"stopped\"}"
}

cmd_uninstall() {
  detect
  remove_container
  purged=false
  if [ "${1:-}" = --purge ]; then
    if [ "$KIND" = container ]; then $CLI volume delete "$VOLUME" >/dev/null 2>&1 || true; else $CLI volume rm "$VOLUME" >/dev/null 2>&1 || true; fi
    rm -f "$TOKEN_FILE" "$URL_FILE" "$SETTINGS"
    purged=true
  fi
  command -v claude >/dev/null 2>&1 && claude mcp remove --scope user rrotor >/dev/null 2>&1 || true
  say "{\"ok\": true, \"container\": \"removed\", \"purged\": $purged}"
}

cmd_deploy() {
  folder="${1:-}"
  commit="${2:-HEAD}"
  [ -n "$folder" ] || fail "deploy FOLDER [COMMIT]"
  address
  need_token
  sha="$(git -C "$folder" rev-parse --verify "$commit^{commit}" 2>/dev/null)" || fail "$commit is not a commit in $folder: commit the program first."
  git -C "$folder" cat-file -e "$sha:glyphh.json" 2>/dev/null || fail "The commit has no glyphh.json at the folder's root."
  ref=HEAD
  git -C "$folder" merge-base --is-ancestor "$sha" HEAD 2>/dev/null || ref=--all
  work="$(mktemp -d "${TMPDIR:-/tmp}/rrotor-deploy.XXXXXX")"
  git -C "$folder" bundle create "$work/program.bundle" "$ref" >/dev/null 2>&1 || fail "git could not bundle the commit."
  { printf '{"commit": "%s", "bundle": "' "$sha"; base64 <"$work/program.bundle" | tr -d '\n'; printf '"}'; } >"$work/body.json"
  header_file
  answer="$(api POST /v1/programs/deploy "$work/body.json")" || { rm -rf "$work"; fail "rrotor is not answering at $ADDRESS."; }
  rm -rf "$work"
  printf '%s' "$answer" | grep -q '"error"' && fail "$answer"
  say "$answer"
}

case "${1:-}" in
  install) shift; cmd_install "$@" ;;
  connect) cmd_connect ;;
  status) cmd_status ;;
  update) cmd_update ;;
  start) cmd_start ;;
  stop) cmd_stop ;;
  uninstall) shift; cmd_uninstall "$@" ;;
  deploy) shift; cmd_deploy "$@" ;;
  mcp-command) address; mcp_command; printf '\n' ;;
  *) say "usage: rrotor.sh install --port PORT|connect|update|status|start|stop|uninstall [--purge]|deploy FOLDER [COMMIT]|mcp-command"; exit 2 ;;
esac
