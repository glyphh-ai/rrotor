# The sandbox

[Docs](../README.md) › Concepts

Every run of a program, and every command of a CLI, is one worker process in a sandbox of its own. The run's only
network is the egress proxy, which lets through the hosts its manifest declares.

**The sandbox.** Each run is one worker process started with `bwrap`:

| Layer | What it holds |
|---|---|
| **bubblewrap** | New user, mount, PID, IPC, UTS, cgroup and network namespaces; `--die-with-parent`, `--new-session`, `--clearenv`. Read-only `/usr` (and its `/lib`, `/bin` links), the version's code at `/program`, its venv at `/venv`, the SDK at `/opt/rrotor`, each part it needs at `/opt/parts/<name>`; writable `/files` (the program's folder), `/data` (its data folder, when the manifest asks) and a private `/tmp`, a tmpfs of half the run's `memory_mb` (64 MB to 2 GB; its pages are memory the data limit does not count). The network namespace has only loopback |
| **Landlock** | Applied by the worker before it imports the program: read only the read-only mounts, write only the writable ones; on ABI 4 and later, TCP only to `127.0.0.1:3128`; on ABI 6, no abstract unix sockets or signals outside the sandbox. A kernel without Landlock refuses runs |
| **seccomp** | A filter built with libseccomp and handed to `bwrap --seccomp`: `ptrace`, `mount`, `unshare`, `setns`, `bpf`, `perf_event_open`, `userfaultfd`, `keyctl`, `io_uring_*`, kernel modules, `kexec`, clocks, `reboot` and others refused; new user namespaces refused; sockets only `AF_UNIX`, `AF_INET`, `AF_INET6`. `no_new_privs` is set |
| **egress** | Inside the namespace the worker forwards `127.0.0.1:3128` to the run's proxy socket, so `HTTPS_PROXY` works for any library. Only `CONNECT` to a declared host's 443 leaves, except a CLI's `keys`: plain HTTP to that exact host, sent on over HTTPS by the proxy with the key set there ([CLIs](clis.md)) |
| **limits** | `prlimit`: data size (the manifest's `memory_mb`), CPU seconds, open files, file size, processes (2048 of rrotord's user: a fork bomb is refused a fork, rrotord itself is not held to it), no core files; the runner's wall clock (`limits.seconds`) kills the run |
| **what a run sends** | Over its channel to rrotord: 2000 log lines, 1000 events (`ctx.emit`) and 1000 checkpoints at most, and 8 MB in all; past either, the rest is dropped and the run's log says so once |
| **runs at once** | 64 workers on a node at most; one more run is refused at once, `failed` `E_BUSY` (never queued: a run waiting on a run it called could wait for ever) |

- **Every layer is checked at start** and shown in `GET /v1/health`; a layer that cannot work makes rrotor refuse
  runs (`E_SANDBOX_UNAVAILABLE`, naming the layer and why). Nothing is skipped silently. A self-hosted rrotor also
  says what its container lacks ([self-hosting](../operations/README.md#self-hosting-in-short)).
- **In a container**, bwrap needs seccomp, AppArmor and `/proc` unconfined (`--security-opt seccomp=unconfined
  --security-opt apparmor=unconfined --security-opt systempaths=unconfined`), and on Ubuntu 23.10 and later the
  host's `kernel.apparmor_restrict_unprivileged_userns=0`. rrotor's own seccomp filter then holds each run. Why,
  exactly: [self-hosting](../self-hosting/README.md#the-containers-privileges-and-why). A Fly machine is a Firecracker
  VM, so none of this applies there.
- **No cgroups per run:** memory, CPU and processes are held by `prlimit`, the `/tmp` size and the wall clock; the
  process limit counts every process of rrotord's user, so a run that forks to it blocks other runs' forks until it is
  killed. Per-run cgroups (`pids.max`, `memory.max`) are the stronger hold where the host delegates them.
- **What a version holds** is checked before anything reads it, at deploy: plain files and folders only (no link,
  no `.gitmodules`, `.gitattributes` or `.lfsconfig`, no Git LFS pointer), `E_DEPLOY`; 5,000 files and 200 MB at
  most, `E_DEPLOY_TOO_BIG`. Its `requirements.lock` is pins and hashes alone (`name==version`, extras and markers,
  `--hash=sha256:`), `E_DEPS` naming the line otherwise: no option of pip's (an index, `--find-links`, `-r`, `-c`,
  `-e`), no URL or path, which uv would fetch or read before any hash; uv installs it with `--no-config` from PyPI
  alone, binary wheels, hashes required, and a failure says uv's first line, no path of the machine in it.
