# Etckeeper Manager

![Etckeeper Manager](etckeeper.png)

A LAN-accessible, single-admin web interface for inspecting and managing the
Git-backed etckeeper repository in `/etc`. It browses the tracked `/etc` tree
and commit history side by side, shows colored diffs across one or more
commits of a file, edits or restores tracked files through `etckeeper commit`,
updates whitelisted `etckeeper.conf` settings, tags apt-driven commits, and
temporarily overlays files from an older commit with an automatic timeout.

The network-facing app runs unprivileged as the `etckeeper-manager` system
user. All root operations go through a narrow, validated helper at
`/usr/local/libexec/etckeeper-manager-helper`, invoked over a no-argument
`sudo -n` allowlist with JSON on stdin/stdout. The helper never exposes a shell
or arbitrary Git commands, and it never changes the ownership or permissions of
`/etc/.git` or `/etc/.etckeeper`.

## Agent Setup

This project expects:

- Pi as the agent runtime.
- DeepSeek models: `deepseek-flash` (default) and `deepseek-v4-pro` (selective escalation).
- `pi-subagents` for `subagent`/`workflow` orchestration and `runs.lanes` task lanes.
- Superpowers skills for brainstorming, planning, TDD, and systematic debugging.

See `AGENTS.md` for task-lane, narrow-subagent, evidence-reporting, reviewer, and RSI rules.

## Installation

The one-time install must be run by you in a terminal with sudo, because the
installer configures the dedicated system user, helper, sudoers rule,
etckeeper hooks, and systemd services. It is idempotent and preserves an
existing admin credential unless you ask to reset it.

```bash
sudo /usr/bin/python3 scripts/install.py
# or, to replace the admin username/password:
sudo /usr/bin/python3 scripts/install.py --reset-admin
```

The installer:

- verifies `etckeeper`, `git`, `/etc/.git`, and `/etc/etckeeper/etckeeper.conf`
  (with Git as the configured VCS);
- creates the `etckeeper-manager` system user;
- prompts for the admin username (default `admin`) and a password of at least
  12 characters, hashes it with scrypt, and writes
  `/etc/etckeeper-manager/config.toml` (`0640 root:etckeeper-manager`);
- copies the app into `/opt/etckeeper-manager`, installs its Python 3.12
  runtime and virtualenv under `/opt/etckeeper-manager` with
  `uv sync --frozen --no-dev` so the service user can read and execute them,
  and installs the stdlib-only helper package for the root-owned system Python
  3.11;
- installs and validates `/etc/sudoers.d/etckeeper-manager` allowing only the
  app user to run the no-argument helper command;
- installs the rollback guards and apt tagging hooks into
  `/etc/etckeeper/{pre-commit.d,pre-install.d,post-install.d}`;
- installs the systemd app service and rollback reap service/timer and
  enables/starts them;
- creates `/etc/tmpfiles.d/etckeeper-manager.conf` and
  `/var/lib/etckeeper-manager` with restrictive ownership.

After installation the service listens on `0.0.0.0:8080` by default. Open
`http://<server-ip>:8080/` from the LAN and log in with the configured admin
credential. If a firewall is enabled, allow TCP port 8080 on the LAN interface
(for example with `ufw allow from 192.168.0.0/16 to any port 8080 proto tcp`).
The base deployment serves plain LAN HTTP; put a TLS-terminating reverse proxy
in front if you need HTTPS, and set `cookie_secure = true` in the config when
doing so.

## Features and behavior

- **Workspace**: collapsible tracked `/etc` tree (internal `.etckeeper` and
  `.gitignore` files are hidden), commit timeline newest first with tag badges,
  per-file history, inline edit, restore from a commit, and colored unified
  diffs. Selecting two commits shows the combined diff; three or more also show
  each consecutive step. Browsing a file at an older commit makes files deleted
  from `HEAD` visible and restorable.
- **Edits and restores**: require a clean tree and commit through
  `etckeeper commit` as `etckeeper-manager <etckeeper-manager@hostname>`.
  Editable files are UTF-8 regular files up to 1 MiB. Binary files and symlinks
  can be restored but not edited in place. A failed commit restores the original
  file state.
- **Settings**: edits a whitelist of `etckeeper.conf` options with strict
  validation because the file is sourced by root scripts: package manager
  choices, boolean options, `PUSH_REMOTE`, and `GIT_COMMIT_OPTIONS`. `VCS` is
  read-only as `git`. Commented defaults and unrelated lines are preserved.
- **Apt tagging**: when enabled (the default), apt runs that produce a new
  etckeeper commit get an annotated `apt-YYYYMMDD-HHMMSS` tag; no new commit
  means no tag. The toggle is on the Settings page.
- **Temporary rollback**: overlay selected tracked files or all tracked files
  from an older commit without moving `HEAD`, rewriting history, or committing.
  The default timeout is 15 minutes (allowed 1–1440 minutes). The absolute UTC
  deadline is persisted in `/var/lib/etckeeper-manager/rollback.json`, so it
  survives app and machine restarts. The rollback ends manually or is restored
  automatically by the rollback timer, which runs after boot and every 15
  seconds. While active, etckeeper commits and apt runs are blocked by hooks.
  External changes made during a rollback are reported before manual end, and
  are backed up under `/var/lib/etckeeper-manager/recovery/` before being
  overwritten or removed.
- **Reboot limitation**: if a rollback is still active and not expired across
  a reboot, early-boot services may read the rolled-back configuration before
  the timer/hook runs. If the deadline passes while the machine is off,
  restoration runs early in boot, but not before systemd's earliest reads of
  `/etc`.
- **Recovery backups**: when external changes must be overwritten on rollback
  end, the helper writes `changes.patch`, copies of deviating files, and
  `recovery.json` under `/var/lib/etckeeper-manager/recovery/`.

## Security notes

- The FastAPI app runs as `etckeeper-manager` and never reads or writes `/etc`,
  `/etc/.git`, `/etc/.etckeeper`, or `etckeeper.conf` directly.
- The helper validates paths relative to `/etc` (no absolute paths, `..`,
  `.git`, or symlink traversal), validates refs, uses argv-only subprocess
  calls with a sanitized environment, and rejects shell metacharacters in
  configuration values.
- Login sessions are signed, HttpOnly, SameSite=Lax cookies with a finite
  lifetime (12 hours by default). State-changing requests require a
  session-bound CSRF token. Failed logins return a generic message after a
  short delay.
- The installer and app never `chmod`/`chown` `/etc/.git` or `/etc/.etckeeper`.
- TLS is not terminated by the app; LAN HTTP is the default. Use a reverse
  proxy and `cookie_secure = true` if you need transport encryption.

## Development and tests

Requires Python 3.12 and `uv`.

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

For local development, set `ETCKEEPER_MANAGER_CONFIG` (see `.env.example`) to a
local TOML file with an admin hash generated via
`etckeeper_manager.core.auth.hash_password`, and run:

```bash
uv run etckeeper-manager
```

The helper is stdlib-only and tested against temporary Git repositories with a
stub `etckeeper` executable, so the test suite needs neither root nor access to
the real `/etc` repository.
