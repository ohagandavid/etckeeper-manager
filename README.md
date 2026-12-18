# Etckeeper Manager

![Etckeeper Manager](etckeeper.png)

A LAN-accessible, single-admin web interface for inspecting and managing the
Git-backed etckeeper repository in `/etc`. It browses every file currently in
`/etc` alongside the commit history, shows colored diffs across one or more
commits of a file, edits or restores tracked files through `etckeeper commit`,
updates whitelisted `etckeeper.conf` settings, tags apt-driven commits, and
temporarily overlays files from an older commit with an automatic timeout.

The FastAPI app runs unprivileged as the operator user under a systemd user
service. Privileged operations go through a narrow, validated, stdlib-only
helper service over the AF_UNIX socket
`/run/etckeeper-manager/helper.sock` (`root:etckeeper-manager`, mode `0660`).
The helper verifies the connecting peer's `SO_PEERCRED` uid against
`/etc/etckeeper-manager/helper.env`. No sudo or sudoers rule is used at runtime.
The helper never exposes a shell or arbitrary Git commands, and it never changes
the ownership or permissions of `/etc/.git` or `/etc/.etckeeper`.

## Agent Setup

This project expects:

- Pi as the agent runtime.
- DeepSeek models: `deepseek-flash` (default) and `deepseek-v4-pro` (selective escalation).
- `pi-subagents` for `subagent`/`workflow` orchestration and `runs.lanes` task lanes.
- Superpowers skills for brainstorming, planning, TDD, and systematic debugging.

See `AGENTS.md` for task-lane, narrow-subagent, evidence-reporting, reviewer, and RSI rules.

## Installation

Run the one-time root bootstrap from the checkout. It configures the privileged
helper service, etckeeper hooks, and rollback timer; it does not copy the app to
`/opt` or install a system app service. The bootstrap creates the
`etckeeper-manager` group, adds the operator to it, enables that user's linger,
and migrates or creates the operator's config at
`~/.config/etckeeper-manager/config.toml` with mode `0600` and operator ownership.
It preserves an existing admin credential unless you request a reset. If the
bootstrap added the operator to `etckeeper-manager`, the operator must log out
and back in (or otherwise start a new session/group context) before the user
service can reach the group-accessible helper socket.

```bash
sudo /usr/bin/python3 scripts/install.py --user "$USER"
# If --user is omitted, SUDO_USER is used when available.
# To replace the admin username/password:
sudo /usr/bin/python3 scripts/install.py --user "$USER" --reset-admin
```

`--reset-admin` prompts for admin credentials. The bootstrap verifies
`etckeeper`, `git`, `/etc/.git`, and `/etc/etckeeper/etckeeper.conf` (with Git as
the configured VCS), installs the helper service and its peer-uid configuration
at `/etc/etckeeper-manager/helper.env`, installs the rollback guards and apt
tagging hooks into `/etc/etckeeper/{pre-commit.d,pre-install.d,post-install.d}`,
and installs/enables the rollback timer. It removes any stale
`/etc/sudoers.d/etckeeper-manager` drop-in, stops/disables/removes a legacy
system `etckeeper-manager.service` if present, and removes
`/etc/etckeeper-manager/config.toml` after successfully migrating it to the
operator config. Root helper, hook, or rollback infrastructure changes require
rerunning this bootstrap (or updating the package).

Deploy and update the app as the operator from the repository checkout, without
sudo:

```bash
python3 scripts/deploy.py
# Routine app update:
git pull && python3 scripts/deploy.py
```

The deploy script ensures the user config exists, runs
`uv sync --frozen --no-dev --python 3.12`, renders the systemd user unit with
this checkout's path at
`~/.config/systemd/user/etckeeper-manager.service`, and runs daemon-reload,
enable, and restart through `systemctl --user`. The app listens on
`0.0.0.0:8080` by default. Open `http://<server-ip>:8080/` from the LAN and log
in with the configured admin credential. If a firewall is enabled, allow TCP
port 8080 on the LAN interface (for example with
`ufw allow from 192.168.0.0/16 to any port 8080 proto tcp`). The base deployment
serves plain LAN HTTP; put a TLS-terminating reverse proxy in front if you need
HTTPS, and set `cookie_secure = true` in the user config when doing so.

## Features and behavior

- **Workspace**: collapsible tree of the current `/etc` worktree (internal
  `.git`, `.etckeeper`, and `.gitignore` files are hidden), commit timeline
  newest first with tag badges, per-file history, inline edit, restore from a
  commit, and colored unified diffs. File rows are color-coded by how recently
  they were committed (rainbow), modified in the worktree (amber), not yet
  committed (green), ignored by etckeeper/Git (gray), or deleted from the
  worktree but present in the most recent 3 commits (red). Selecting two
  commits shows the combined diff; three or more also show each consecutive
  step. Browsing a file at an older commit makes files deleted from `HEAD`
  visible and restorable. The tree includes a search filter for file paths, and
  the History, Compare Selected Commits control, and diff output share the
  right-hand column.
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
- **History compaction**: repository-wide compaction of `/etc`; combine all
  commits older than a selected commit into a single root commit while
  preserving the selected commit and newer commits (trees, messages, authors,
  and commits). It requires a clean tree, a
  single local branch with linear history, no active rollback, and no
  remote-tracking refs or stashes. Tags pointing at rewritten or combined-away
  commits are moved with the rewrite, so tags on combined-away commits point to
  the new combined commit (whose tree is the newest combined commit's tree).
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

- The FastAPI app runs as the operator user and never reads or writes `/etc`
  directly; the root helper performs privileged filesystem and etckeeper work.
- Runtime privilege separation uses the AF_UNIX socket
  `/run/etckeeper-manager/helper.sock`, owned by `root:etckeeper-manager` with
  mode `0660` (the root helper resolves and sets the group itself; its child
  processes keep the root primary group). The helper verifies `SO_PEERCRED`
  against the expected uid in `/etc/etckeeper-manager/helper.env`, enforces
  request-size/time limits and bounded concurrency, and serializes operations
  against the shared `/etc` worktree. Sudoers is not used at runtime.
- The helper validates paths relative to `/etc` (no absolute paths, `..`,
  `.git`, or symlink traversal), validates refs, uses argv-only subprocess
  calls with a sanitized environment, and rejects shell metacharacters in
  configuration values. Worktree listings include tracked, modified,
  untracked, and ignored files; content reads never follow symlinks outside
  `/etc`, and only clean tracked UTF-8 regular files are editable. Because the
  tree reflects every file, an authenticated admin can read ignored and
  untracked files visible in `/etc`, including files whose permissions allow
  the root helper to read secrets; use the app only on a trusted LAN.
- Login sessions are signed, HttpOnly, SameSite=Lax cookies with a finite
  lifetime (12 hours by default). State-changing requests require a
  session-bound CSRF token. Failed logins return a generic message after a
  short delay.
- The bootstrap and app never `chmod`/`chown` `/etc/.git` or `/etc/.etckeeper`;
  helper and hook changes remain privileged and require a root bootstrap or
  package update.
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
local TOML file (the deployed operator config is
`~/.config/etckeeper-manager/config.toml`) with an admin hash generated via
`etckeeper_manager.core.auth.hash_password`, and run:

```bash
uv run etckeeper-manager
```

The helper is stdlib-only and tested against temporary Git repositories with a
stub `etckeeper` executable, so the test suite needs neither root nor access to
the real `/etc` repository.
