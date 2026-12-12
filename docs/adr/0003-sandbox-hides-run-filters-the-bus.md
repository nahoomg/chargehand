# 0003: The sandbox hides /run, filters the session bus, and scopes abstract sockets

- **Status:** accepted
- **Date:** 2026-12-11

## Context
SPEC §6.5's first bwrap profile bound `/` read-only and hid only `$HOME` and `/tmp`. A read-only mount doesn't stop a process from connecting to a socket, so on the development machine a sandboxed worker could reach:
- `/run/docker.sock`. The user is in the `docker` group, so this is root on the host.
- libvirt's sockets and the system bus.
- The session bus at `/run/user/<uid>/bus`, and through it `systemd --user` and Flatpak's host commands. Both start processes outside the sandbox.
- The SSH and gpg agents under `/run/user/<uid>`.
- The X server, through its abstract socket. With `xhost +si:localuser:<user>`, any process of the user that reaches it can type into the user's windows. Abstract sockets live in the network namespace, which the worker shares because agy needs the network, so no mount hides them.

agy still has to sign in. It reads its login from the OS keyring through the Secret Service on the session bus, and finds the bus at `/run/user/<uid>/bus` even when no variable names it (docs/SPIKE.md P5b).

## Decision
- **/run:** bwrap mode mounts an empty tmpfs over all of `/run` and binds back only the file `/etc/resolv.conf` points to. It also unshares System V IPC.
- **The session bus:** only the worker gets it, and only through a filter.
  - Chargehand runs `xdg-dbus-proxy <bus> <socket> --filter --talk=org.freedesktop.secrets` outside the sandbox, from just before the worker starts until it exits.
  - The worker's sandbox binds the proxy's socket at `/run/user/<uid>/bus`.
  - Setup, verify, extra and `verify_merged` get no bus at all.
- **Abstract sockets:** when the kernel has Landlock scopes (ABI 6, Linux 6.12), the launcher `python -I -m chargehand.confine` restricts itself before it execs bwrap. Every process in the sandbox then can't connect to an abstract unix socket, or send a signal, outside the sandbox.
- **Run clones copy their objects** (`git clone --local --no-hardlinks`, for the merged clone too). `git clone --local` hardlinks object files, and a hardlinked file shares its inode with the main repo's. Sandboxed code that can write the clone could `chmod u+w` a pack and rewrite it, corrupting the main repo. The reviewer showed `git fsck` failing in the main repo after one such write from inside bwrap.
- **The probe:** it needs xdg-dbus-proxy whenever there's a session bus, and runs in a sandbox shaped like the worker's, with that bus. So `auto` doesn't pick a sandbox that would break agy's sign-in.

## Consequences
- The worker can't reach the Docker daemon, libvirt, the system bus, `systemd --user`, Flatpak, or the SSH and gpg agents. With Landlock scopes it can't reach the X server either. `tests/test_sandbox.py` checks each of these.
- **Accepted risks:**
  - The worker can read and change every item in the user's unlocked keyring, not only agy's. On the development machine that includes gh's GitHub token. A user who doesn't accept this keeps such secrets out of the login keyring, or uses scoped mode only with trusted tickets.
  - The worker reaches services on localhost over TCP, since it shares the network.
  - Sockets outside `/run`, `/tmp` and `$HOME` stay reachable.
  - Without Landlock scopes (kernels before 6.12, including CI's), abstract sockets stay reachable too. `doctor` warns about it.
  - **Paths the worker writes, which the host uses later.** These are `[sandbox] rw_paths` (by default the cargo registry and git checkouts, and uv's cache) and agy's state directory. The user's cargo builds compile those crate sources, `build.rs` included. uv installs the cached wheels. The user's interactive agy, and scoped-mode workers, read agy's settings and state. A poisoned entry can run code on the host later.
    - Setting `rw_paths = []` closes the cache half, at the cost of downloads inside every sandbox.
    - A follow-up tests agy with its state directory bound read-only, and whether the `rw_paths` defaults should be empty (decided 2026-12-12).
- **Tools that live under /run disappear,** such as NixOS's `/run/current-system`. v0.1 doesn't support those systems.
- **Cost of copying:** a dispatch on a large repository takes longer and uses more disk.
- **New dependency:** bwrap mode on a desktop needs xdg-dbus-proxy, which Flatpak also uses. sd-bus clients such as `busctl` can't connect through version 0.1.5 ("Invalid message header read"), but GDBus and clients that wait for each authentication reply, as godbus does, can. The live checks confirm that agy signs in through it.
- **Revisit** when agy can sign in without the session keyring, which would let the worker go without a bus. Revisit too if bwrap gains native Landlock support, or if the worker can do without the network.
