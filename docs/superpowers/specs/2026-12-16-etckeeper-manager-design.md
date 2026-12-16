# Etckeeper Manager — Design

## Intent & Why

Build a web interface for the etckeeper installation on this machine. It is a
single-admin tool reachable on the local network for inspecting and managing
the Git-tracked configuration repository in `/etc` without dropping to a root
shell.

The administrator can browse the tracked `/etc` tree beside the commit history,
inspect colorful diffs across one or more commits of a file, edit or restore
files with a new commit through etckeeper, change common etckeeper settings,
tag `/etc` changes after `apt` runs, and temporarily roll selected files or all
tracked files back to an earlier commit with an automatic timeout.

The temporary rollback is for testing or recovering an older configuration
without rewriting history or losing the current configuration. The timeout is
a safety net: if the administrator does not explicitly end the rollback, the
previous state is restored automatically, including when the deadline passes
while the machine is rebooting or powered off.

## Goals

- Browse tracked `/etc` files in a collapsible tree and commits in a second
  pane, with etckeeper/apt tags visible on commits.
- Compare two or more commits of a selected file with colored unified diffs:
  one combined diff plus each consecutive step when more than two commits are
  selected.
- Edit a tracked text file in place, or restore a file from a commit. Both
  create a new commit through `etckeeper commit`.
- Configure whitelisted `/etc/etckeeper/etckeeper.conf` settings from the UI.
- Tag commits produced by apt runs with annotated `apt-YYYYMMDD-HHMMSS` tags;
  the behavior is toggleable in the UI and enabled by default.
- Start a targeted or broad temporary rollback to a commit, with a configurable
  timeout. The rollback survives app and machine restarts and ends by itself at
  the deadline or manually.
- Expose the UI on the LAN behind a single-admin login.
- Run the network-facing app unprivileged and put all root operations behind a
  narrow, validated helper. Do not change `/etc/.git` or `/etc/.etckeeper`
  permissions.
- Leave the installed system testable without root by exercising the helper
  core against temporary Git repositories.

## Non-goals

- Version control systems other than Git, or repositories other than `/etc`.
- Multi-user accounts, roles, audit logs beyond Git history, or notifications.
- TLS termination inside the app. The app serves HTTP on the LAN by default;
  it can sit behind a reverse proxy if TLS is wanted later.
- Editing binary files or symlinks in place. Restoring tracked files and
  symlinks is supported.
- Restoring untracked or ignored files. Broad rollback affects tracked files
  only.
- Merging conflicts or overwriting uncommitted changes.
- Arbitrary Git commands, arbitrary shell commands, or creating arbitrary tags
  from the UI.
- Replacing etckeeper's daily autocommit job or apt integration; the app layers
  hooks around them.
- Syntax-highlighted diffs. "Colorful" means readable add/delete/hunk colors.
- Browser-based first-run setup. A one-time install script configures the
  admin credential and privileged pieces.

## Anti-goals

- The network-facing web process must never run as root.
- The helper must never expose a shell, arbitrary Git arguments, or arbitrary
  file operations.
- Never `chmod`/`chown` `/etc/.git` or `/etc/.etckeeper` to make the app work.
- Never rewrite Git history, force-reset `HEAD`, or make a commit for a
  temporary rollback.
- Never overwrite dirty tree changes or unexpected files during a rollback or
  other mutation without reporting it.
- Never allow apt or an etckeeper commit to proceed while a rollback is active.
- Never write etckeeper configuration values that can execute shell code when
  etckeeper sources `etckeeper.conf`.

## Constraints

- Repository is the existing uncommitted FastAPI starter using Python 3.12,
  `uv`, Ruff, mypy `strict = true`, pytest, and `src/` layout.
- `AGENTS.md`: Python-first; FastAPI; HTMX/server-rendered templates for
  Python-centric interactive sites; Pydantic; avoid unnecessary abstractions;
  tests use pytest/HTTPX; no JS application.
- Machine: Debian 12, systemd 252, git 2.39.5, etckeeper 1.18.20 with
  `VCS="git"`.
- `/etc/.git` and `/etc/.etckeeper` are `700 root:root`; `/etc/etckeeper` and
  its hooks/configuration are root-owned. `sudo` requires a password for the
  normal user, so setup is a one-time user-run step.
- Existing apt integration calls `etckeeper pre-install` and `post-install`
  from `/etc/apt/apt.conf.d/05etckeeper`; the existing
  `post-install.d/50vcs-commit` hook already commits package-driven changes.
- Helper must run on the root-owned system Python 3.11 (`/usr/bin/python3`),
  using only the standard library, so root does not execute code from a
  user-writable virtualenv. App code uses project Python 3.12.
- The helper is installed root-owned outside the project tree. The app never
  calls git, etckeeper, or file writes directly.

## Approaches Considered

### Privilege model

1. **Run the FastAPI service as root.** Simplest, but puts the entire
   network-facing request surface in a root process.
2. **Loosen `/etc/.git` ownership/permissions.** Still cannot write root-owned
   files under `/etc`, weakens etckeeper's protection, and does not solve apt
   hook/config writes.
3. **Chosen — unprivileged app plus a root-owned helper invoked through a
   no-argument `sudo -n` allowlist.** The helper reads a JSON request from
   stdin and performs only explicit operations. A persistent root socket
   daemon was considered, but per-request execution through sudo has a smaller
   surface and no listening root process.

### UI stack

1. **TypeScript/React SPA.** Adds a build toolchain and conflicts with the
   Python-first/HTMX guidance.
2. **API only.** Does not satisfy the requested interface.
3. **Chosen — FastAPI with Jinja2 server-rendered templates and HTMX, plus a
   small amount of vanilla JS for tree/selection polish.** HTMX is vendored as
   a static asset so the UI works without internet access.

### Application state

1. **SQLAlchemy/SQLite database shared with the helper.** The helper needs
   rollback state for commit/apt guards; sharing a database across the
   privilege boundary adds permissions and migration complexity.
2. **Chosen — root-owned JSON state file managed by the helper.** The app asks
   the helper for rollback status. The starter's Item CRUD, SQLAlchemy,
   Alembic, and database dependencies are removed as unused scaffolding.

### Temporary rollback

1. **Detached `HEAD` or `git reset --hard target`.** Moves repository state,
   risks accidental commits onto the wrong state, and can destroy changes.
2. **Commit the rollback and revert it later.** Pollutes history and interacts
   badly with apt/etckeeper commits.
3. **Chosen — overlay target files into the working tree without moving
   `HEAD` or committing.** A persisted state record and guard hooks block
   commits and apt while active; restoring overlays the saved base commit back
   into the working tree.

## How It Works

### Privilege boundary and helper protocol

- The app runs as a dedicated unprivileged user `etckeeper-manager` under
  systemd. For development it can run as the normal user.
- The helper is a stdlib-only Python 3.11 program installed root-owned at
  `/usr/local/libexec/etckeeper-manager-helper` with its supporting root-owned
  files outside `/home`. It is invoked as:

  ```text
  sudo -n /usr/local/libexec/etckeeper-manager-helper
  ```

  with a JSON request on stdin and a JSON response on stdout. The sudoers
  drop-in permits only the app user and only the no-argument command.
- The helper also accepts internal root-only commands used by systemd and the
  etckeeper/apt shell hooks (for example reap-expired, guard-commit,
  guard-apt, record-apt-head, tag-apt). The sudoers rule prevents the app from
  passing those arguments.
- Responses use a consistent envelope: success with data, or failure with a
  stable error code and human-readable message. Domain errors are reported
  as JSON; fatal protocol errors are logged.
- Mutating operations take an exclusive lock in `/run/etckeeper-manager/`.
  The helper serializes access to Git and rollback state.
- Every Git/etckeeper invocation uses an argv list, fixed working directory
  `/etc`, sanitized environment, and no shell. Commit author/committer identity
  is fixed to `etckeeper-manager <etckeeper-manager@hostname>`.
- The helper validates every path: relative to `/etc`, normalized, no `..`,
  never inside `.git`, and no symlink following when writing or deleting.
  Commit refs are resolved with `git rev-parse --verify` before use; values
  beginning with `-` are rejected for refs/options and `--` terminates
  pathspecs.
- Read operations cover status, tracked tree, commits (paginated, newest
  first), per-file history, file content at a ref, raw unified diff(s), config
  values, apt-tag toggle state, and rollback state. Mutations cover edit file,
  restore file, update config, set apt-tag toggle, start rollback, and end
  rollback. Internal operations cover reaping expired rollback and the
  guards/hooks.
- No direct SQL/config editing from the app; everything crosses the helper.

### Authentication and LAN exposure

- One admin credential is configured by the install script. The username and a
  salted scrypt password hash live in
  `/etc/etckeeper-manager/config.toml` (`0640 root:etckeeper-manager`), along
  with a random session secret and bind settings. Dev mode reads the same
  settings from `.env`.
- Login creates a signed, HttpOnly, SameSite=Lax session cookie with a finite
  lifetime (12 hours). All state-changing requests require a session-bound
  CSRF token. Failed logins return a generic message with a short delay.
- Default bind is `0.0.0.0:8080`; port and bind address are configurable in
  the manager config. `Secure` cookies are configurable but default off because
  the base deployment is LAN HTTP. Installing/running behind TLS is optional
  and outside the app.
- Unauthenticated requests redirect to `/login` for pages and return `401` for
  HTMX/JSON actions.
- Password change is not a UI feature; rerunning the install script with a
  reset option sets a new credential.

### Workspace UI

- Pages: `/login`, `/` (workspace), `/settings`, `/logout`. HTMX partials
  refresh individual panes and status banner.
- Workspace layout:

  ```text
  +--------------------------------------------------------------------------+
  | Etckeeper Manager    [Rollback active — ends in 12:34]   Settings  Logout|
  +---------------------------------+----------------------------------------+
  | /etc tracked file tree          | Commits (newest first, tags visible)   |
  |  > apt                          |  [x] abc1234 apt-20261216-021500 ...  |
  |  > ssh                          |  [ ] def5678 committing changes ...    |
  |    sshd_config                  |                                        |
  |  > ...                          |                                        |
  +---------------------------------+----------------------------------------+
  | File / commit selection: combined diff, step diffs, content/editor       |
  +--------------------------------------------------------------------------+
  ```

- **Tree pane:** tracked paths shown relative to `/etc` in a collapsible
  directory tree. The tree defaults to `HEAD` and can switch to the selected
  commit so files deleted from `HEAD` remain discoverable and restorable.
  Clicking a file selects it; checkboxes select files for targeted rollback.
  Symlinks are marked; ignored/untracked files are not shown. Internal
  etckeeper metadata files (`.etckeeper`, `.gitignore`) are hidden from the
  browser tree but still handled internally by commits and rollbacks.
- **Commit pane:** repository timeline newest first, paginated/load-more, with
  tags rendered as badges. Selecting a file switches the pane to that file's
  history; an "All commits" toggle returns to the repository timeline.
- **Diff/editor pane:** selecting two commits diffs older → newer for the
  selected file. Selecting three or more shows a combined oldest → newest diff
  plus one diff block per consecutive pair. The helper supplies raw unified
  diffs; the app parses them into escaped structured hunks with line numbers
  and colors (green additions, red deletions, blue hunk headers, neutral
  context). Binary diffs show a notice; very large diffs are truncated with a
  clear limit.
- **File actions:** clicking a file shows its content at `HEAD` (or selected
  commit when browsing history), mode, size, and whether it is editable.
  Editable files are UTF-8 regular files up to 1 MiB; the editor has a commit
  message field with a sensible default. Restoring a file uses the selected
  commit as the source and always asks for confirmation. Symlinks display
  their target and can be restored but not edited in place; binary files show
  a notice and can be restored.
- **Rollback controls:** choose a target commit, choose targeted checked files
  or broad (all tracked files), choose a timeout, and confirm. Default timeout
  is 15 minutes; allowed range is 1–1440 minutes. While active, a banner on
  every page shows target, scope, deadline/countdown from server time, and an
  **End rollback now** button. Status is refreshed periodically over HTMX.

### Edit and restore commits

- Before any edit, restore, config update, or rollback start, the helper
  requires a clean tree (`git status --porcelain` empty for tracked and
  untracked non-ignored files). Dirty trees are refused with the list of dirty
  paths rather than auto-committing or mixing changes.
- **Edit:** validate path is a tracked UTF-8 regular file, size ≤ 1 MiB, write
  atomically in the same directory while preserving mode/owner, then run
  `etckeeper commit -m <message>`. If the commit fails, restore the original
  file state before returning the error.
- **Restore:** resolve path in the source commit; restore regular file,
  symlink, or content as appropriate; apply that path's mode/ownership from
  the source commit's `.etckeeper` metadata; then commit through etckeeper.
  If the path is absent in the source commit, return an error. Restoring a file
  deleted in `HEAD` but present in the source commit recreates and commits it;
  selecting an older commit in the tree pane makes such files reachable.
- Both operations never use `git commit` directly, so etckeeper's metadata
  hooks run. Success returns the new commit SHA and message.

### Temporary rollback state machine

- State lives in `/var/lib/etckeeper-manager/rollback.json`, root-owned
  `0600`, with an exclusive lock. Only one rollback may be active.
- Fields include: id, base commit (current `HEAD` at start), target commit,
  scope (`files` or `all`), affected tracked paths, timeout seconds, start
  time, and an absolute UTC deadline (`expires_at`). The deadline is persisted
  so it survives app and machine restarts.
- **Start:** require a clean tree, no active rollback, a valid target commit,
  and for targeted mode at least one selected tracked path that differs.
  Compute tracked path changes from base to target (no renames expansion
  needed: treat delete+add explicitly). For broad mode include all differing
  tracked paths; for targeted mode only the selected paths. Overlay target
  content/symlinks into `/etc` without moving `HEAD` or committing. Remove
  base paths that do not exist in target (for broad, or selected paths if
  applicable). Apply target `.etckeeper` metadata for the affected paths,
  and for broad mode create/remove empty tracked directories as needed.
  Untracked/ignored files are left alone. Persist state atomically.
- **During rollback:** UI mutations are disabled and the helper rejects every
  mutation except ending or reaping the rollback. The pre-commit and apt
  pre-install hooks call the helper guard. If the deadline has passed, the
  helper first restores the base state and then allows the operation;
  otherwise it aborts with a clear error. The helper also reaps expired state
  before every operation.
- **Timeout persistence:** a systemd timer runs the helper reap command every
  15 seconds and shortly after boot. The state file is the source of truth, so
  a reboot while active keeps the same deadline; an expired rollback is
  restored on the next reap/boot check. If the machine was off past the
  deadline, restoration happens as early as the boot unit can run after local
  filesystems are ready.
- **End (manual or expired):** compare current tracked state for affected
  paths against the expected target overlay. On deviations, save a recovery
  bundle (unified patch plus copies of changed tracked files) under
  `/var/lib/etckeeper-manager/recovery/` before overwriting. Manual end
  reports deviations and requires confirmation to continue; automatic timeout
  backs them up and proceeds. Restore base versions, recreate deleted base
  files, remove target-only overlays, restore base metadata including empty
  directories, verify the tree matches base `HEAD`, then clear state. No
  commit is created and history is unchanged.
- Restoration is idempotent and keeps state until verified so a crash or
  failed restore can retry on the next reap.
- **Reboot limitation:** if a rollback is active and not expired across a
  reboot, services may read the rolled-back configuration before any app
  hook runs. If expired while powered off, restoration occurs early in boot
  but cannot precede systemd's earliest reads of `/etc`. This is documented
  in the UI and README.

### Apt tagging

- Two small root-owned hook scripts are installed by setup:
  - `/etc/etckeeper/pre-install.d/90manager-record-head`, after etckeeper's
    existing `50uncommitted-changes` and guarded by the rollback guard,
    records the current `HEAD` for this apt run when tagging is enabled.
  - `/etc/etckeeper/post-install.d/90manager-tag-apt`, after the existing
    `50vcs-commit`, compares current `HEAD` with the recorded value. If a new
    commit was made, it creates an annotated tag `apt-YYYYMMDD-HHMMSS`
    (local time; numeric suffix on collision) on that commit, with the tagged
    commit's message in the annotation. No new commit means no tag.
- The hooks delegate logic to helper internal commands, so tagging behavior is
  tested in Python against temporary repositories. Hooks never fail apt: tag
  errors are logged and the apt run continues.
- Enabling/disabling is stored in
  `/var/lib/etckeeper-manager/apt-tag.enabled` (default enabled), managed by
  the helper and checked by the hooks. Tags appear in the commit pane.

### Configuration UI

- The settings page edits a whitelist of `/etc/etckeeper/etckeeper.conf`
  values:
  - `HIGHLEVEL_PACKAGE_MANAGER` and `LOWLEVEL_PACKAGE_MANAGER` from known safe
    enum lists;
  - boolean-style options `AVOID_DAILY_AUTOCOMMITS`,
    `AVOID_SPECIAL_FILE_WARNING`, `AVOID_COMMIT_BEFORE_INSTALL`;
  - `PUSH_REMOTE` as space-separated valid remote names;
  - `GIT_COMMIT_OPTIONS` as safe option tokens.
- `VCS` is displayed read-only as `git`; changes to unsupported VCS are
  rejected.
- Values are strictly validated (no newlines, quotes, backslashes, or shell
  metacharacters) because `etckeeper.conf` is sourced by root scripts. The
  helper updates only matching whitelisted lines in place, preserving comments
  and unrelated lines, writes atomically as root while preserving file
  mode/owner, requires a clean tree, and creates a commit through etckeeper.
- A separate toggle controls apt auto-tagging and takes effect immediately.
- The helper's config read reports both commented defaults and active values so
  the form reflects the actual behavior.

### Installation and development

- A one-time root install script (`scripts/install.sh`) is run by the user in
  a terminal and is idempotent:
  - verify etckeeper/git and `/etc/.git` exist with Git VCS;
  - prompt for admin username/password (unless preserving existing config),
    generate the scrypt hash and random session secret, create manager config;
  - install the root-owned helper and supporting files under `/usr/local`
    or `/opt` (not from the user-owned checkout);
  - install and `visudo -cf` a sudoers drop-in for the dedicated app user and
    no-argument helper command;
  - install the four etckeeper hooks, systemd app service, rollback reap
    service/timer, and directories with restrictive ownership;
  - install the app into a root-owned location/service environment and enable
    the services;
  - leave `/etc/.git` and `/etc/.etckeeper` ownership/permissions untouched.
- The README documents the one-time sudo requirement, LAN URL/firewall port,
  default admin setup, timeout behavior, and reboot limitation.
- For development/tests no root is needed: the helper core accepts temporary
  etc/state directories, tests use a temporary Git repository and a stub
  `etckeeper` executable that stages and commits, and API tests inject a fake
  helper client. Real `/etc` integration happens only through the user-run
  install script.

## Testing Strategy

- Unit: diff parser, config validation/preservation, password hashing and
  session/CSRF helpers, metadata line parser, rollback planning, helper path
  validation and protocol errors.
- Helper integration against temporary repos: clean-tree enforcement, edit and
  restore create commits via etckeeper, symlink/binary handling, restore
  failure rollback, broad/targeted rollback apply and exact end restore,
  timeout expiry, persistence across a fresh helper process (simulated reboot),
  deviation backup, guard blocking commit/apt, apt tag created only when a
  new commit appears and toggle respected.
- Web integration with FastAPI TestClient/HTTPX and fake helper: login,
  CSRF, unauthorized responses, tree/commit/diff rendering, multi-commit diff
  output, editor/restore validation, settings validation, rollback banner and
  actions, error states.
- Security checks: traversal/`.git` rejection, symlink write rejection, option
  injection rejection, config metacharacter rejection, helper no-args sudo
  allowlist documented and file modes/ownership verified by install script.
- Ruff, formatting, and mypy strict must pass.

## Risks and Limitations

- A rollback changes live `/etc` files; running services may pick up the old
  configuration, and a reboot while active can let early-boot services use it.
- LAN HTTP does not encrypt the admin password or session cookie in transit;
  TLS via a reverse proxy is optional and out of scope.
- Broad rollback covers tracked files only; ignored/untracked files remain.
- Only one rollback can be active. Rollback requires a clean tree; concurrent
  external edits during rollback are backed up, not merged.
- File editing is limited to UTF-8 regular files up to 1 MiB; diffs are capped
  and truncated with a notice.
- Setup cannot be executed by the coding agent because sudo requires a
  password; it is delivered as a user-run script.

## What's Left to the Builder

- Exact JSON request/response field names and operation names for the helper.
- Exact template/partial structure, CSS styling, and small JS interactions.
- Exact metadata parser implementation and empty-directory bookkeeping.
- Install script packaging details and helper internal command names.
- Test fixture implementation and page-size/diff-size constants.

## Decisions Made Here

- Unprivileged app plus no-argument `sudo -n` root helper; no root-owned
  network daemon and no `/etc/.git` permission changes.
- FastAPI + Jinja2 + HTMX with vendored HTMX; no SQL database, no SPA.
- Timeout default 15 minutes, configurable 1–1440 minutes, persisted as an
  absolute deadline across reboots; manual **End rollback** also available.
- Apt and etckeeper commits are blocked while rollback is active; expired
  rollback auto-restores first.
- Rollback never creates a commit and never moves `HEAD`; history is unchanged.
- Edit/restore/config changes create commits through `etckeeper commit` and
  require a clean tree.
- Commits identify as `etckeeper-manager <etckeeper-manager@hostname>`.
- Apt tags are annotated `apt-YYYYMMDD-HHMMSS`, created only when an apt run
  produced a new commit, enabled by default.
