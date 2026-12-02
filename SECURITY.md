# Security

## Reporting a vulnerability

Email **support@glyphh.ai** with "rrotor security" in the subject. Please do not open a public issue for a
vulnerability.

Say what you found, how to reproduce it (the version from `GET /v1/health`, the mode, the request or the program),
and what it lets someone do. Leave out real tokens, keys and secrets.

rrotor is a research project maintained by a small team. We will acknowledge a report, work on a fix, and credit
you in the changelog if you want that. There is no bug bounty.

## What is in scope

- An escape from a run's sandbox (bubblewrap, Landlock, seccomp, the limits), or a run reaching a host its manifest
  does not declare.
- Getting past the gate: a call let in without the local token, a runtime key or a sign-in the rrotor accepts.
- Reading a secret's value from anything but the run it was handed to.
- One caller reading or changing another's CLI sign-in.
- Code of a program or a CLI running outside the sandbox, at deploy or at run.
- A node joining a cluster without its secret.

## What to know when you run it

- **The container's privileges.** rrotor needs seccomp, AppArmor and `/proc` unconfined to build a sandbox for each
  run; it asks for nothing else, runs as an unprivileged user on a read-only root, and refuses runs when a sandbox
  layer cannot work ([why](docs/self-hosting/README.md#the-containers-privileges-and-why)).
- **A local rrotor** answers on loopback only and refuses any web page's `Origin`.
- **A backup of `/data`** holds the vault's key. Keep it as you keep a secret.
- **What is not enforced** is said where it applies: for instance, what an allowed CLI command does inside the
  sandbox with the arguments it was allowed ([CLIs](docs/concepts/clis.md)).

## Supported versions

Fixes go to the `main` branch and the next image. Earlier versions are not patched.
