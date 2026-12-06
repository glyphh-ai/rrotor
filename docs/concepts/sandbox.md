# The sandbox

[Docs](../README.md) › Concepts

Every program version, and every command of a CLI, runs in a worker process in a sandbox of its own. A program's
calls share its version's live worker, each on a thread of its own, until it has been idle for `RROTOR_LIVE`
seconds ([live programs](#live-programs)); a program that says `"reuse": false` has a process for each run. The
only network is the egress proxy, which lets through the hosts the manifest declares.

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

## Live programs

A program's first call starts its version's worker: in its sandbox, locked down, the program imported. It stays
live and takes every call of that version after it, each run on a thread of its own, so a call starts nothing. It
is stopped once no call has come for `RROTOR_LIVE` seconds (60; 0: none kept live, a process for each run), so
memory goes only to the programs being called.

- **Many runs at once.** A worker takes `RROTOR_LIVE_THREADS` runs at once (16); past that another is started, four
  a version at most; past those a run starts a process of its own. A worker is recycled after an hour: it takes no
  new run and stops once its runs are done.
- **What runs share.** The runs of one version share its process: its module's globals, its memory limit
  (`memory_mb` is the worker's, not each run's), its `/tmp`. Each run keeps its own ctx, inputs, caller, state,
  log and output. Different programs, and different versions, never share a process.
- **Stopping a run.** A run past its seconds, or cancelled, is stopped where it is by an exception raised in its
  thread, between Python's instructions. A call blocked in C (a `time.sleep`, a socket read) finishes first: a
  cancel is answered after two seconds all the same, and a run that does not stop retires its worker (stopped once
  its other runs are done).
- **Waiting.** A run waiting for an approval or an answer gives its thread back; its answer starts it again,
  from its checkpoints, in whichever worker is live then.
- **Signals** are the main thread's: a program run live cannot install a signal handler.
- **`"reuse": false`** in `glyphh.json` gives every run a process of its own, as before: for a program that keeps a
  call's things in its globals, or runs what a person gave it.
