# Minos Agent Instructions

## Authority

Read `SPEC.md`, `docs/v0.0.1/decisions.md`, and the active GitHub issue before
changing code. Do not let an implementation shortcut silently override an
accepted decision.

## Priorities

Security, correctness, and measured performance are co-equal release
requirements. A release must satisfy all three. Tradeoffs among them require
representative evidence, documented limits, and explicit review. Developer
convenience follows these requirements and does not override them.

Minos must be faster than incumbent workflows, but performance claims require
representative benchmarks. Never weaken validation, provenance, privacy, or
determinism for an unmeasured optimization, and do not dismiss a measured
performance regression for developer convenience.

## Agent workflow

Queued work runs through the role skills on the project board named in
`.agents/cos.json`. The approver escalates by `.agents/escalation.md`; retro
appends to `.agents/retro.jsonl` and proposes rule changes as pull requests.
When a repeat review finds no error in the program and wants only tests or texts
changed, the work continues without asking the owner, who is told about it. A
second review that finds a real error still goes to the owner, as does every
merge that the escalation policy sends there.

## Work Rhythm

- Work in one checkout of this repository, wherever the environment places
  it, and switch branches there. Do not create Git worktrees for this
  repository.
- Work in small, coherent chunks with explicit acceptance criteria.
- After each chunk, run checks relevant to its changed boundary and show the
  diff and evidence. Run the full repository checks before submitting code.
  Reserve fault injection, container, cloud, and host checks for changes to
  those boundaries; verify real behavior there before claiming success.
- Review substantial or safety-sensitive changes with the `reviewer` skill,
  applying its TigerStyle profile (this repository adopts TigerStyle) and
  Architecture Profile: Tier 1 below, not every small edit. Pause for user
  review at decisions and risk boundaries.
- Keep one reviewable purpose per commit and use short imperative subjects.
- Update docs, CHANGELOG and README in the same PR as the change. Never open a
  documentation-only follow-up PR; a change and its documentation are reviewed
  together. Open work lives
  in GitHub issues, not in a TODO file: add, update or close the owning issue
  with the change. Write `Closes #N` only when the merge itself finishes the
  issue; when an owner step follows the merge (a publish, a deploy, external
  evidence), write `Refs #N` and close the issue after that step. Record
  post-deployment evidence in issue comments and fold it into the next PR.
  At merge GitHub closes every issue named after a closing word (close, fix
  or resolve, in any form such as closes, fixed or resolves) anywhere in the
  pull request title, body or commit messages. Use those words before `#N`
  only on the `Closes #N` line; everywhere else name the issue with
  `Refs #N`.
- Never modify or discard user changes outside the agreed chunk.

## Implementation

- Use the Python standard library when it is the clearest adequate choice. Use
  maintained libraries when they materially improve correctness, security,
  interoperability, performance, or maintainability. Approved foundation tools
  include uv, Pydantic, HTTPX, pytest, and Loguru. Add a dependency only when
  code uses it, its boundary is defined, and its purpose and licence are
  reviewed.
- Use Pydantic at untrusted input and configuration boundaries. Keep domain
  behavior independent of transport, persistence, and serialization libraries.
- Keep control flow explicit and bounded. Handle every error path; never advance
  watcher state after an incomplete, ambiguous, or failed operation.
- Comments explain non-obvious intent, invariants, or source constraints. Do not
  narrate syntax. A comment is a tool pragma or one line starting `Why: ` in the
  file's comment syntax; a reason that spans modules goes in a decision record.
  Name a shortcut in an issue, not a comment; Ruff's `FIX` and `ERA001` rules
  enforce it.
- Production code must be warning-clean under Ruff, BasedPyright, and mypy.

## Architecture Profile

This repository adopts **Architecture Profile: Tier 1** from the `reviewer`
skill (`references/architecture-profile.md`), mapped to Minos's package layout:

- **Inward dependency direction** (enforced mechanically by
  `tests/test_architecture_boundaries.py` in `pytest` and CI):
  - `minos.domain` imports no sibling `minos.*` packages and no transport,
    persistence, network, serialization, or filesystem libraries.
  - `minos.store` does not import `minos.http`, `minos.cli`, `minos.grouper`,
    or transport, network, or cloud SDK libraries.
  - `minos.grouper` does not import `minos.http`, `minos.cli`, or transport,
    network, or cloud SDK libraries.
- **Thin entrypoints and composition root:** `minos.http` and `minos.cli`
  parse and validate external input, invoke domain, store, grouper, or ingest
  workflows, and format responses or exit codes. Wire concrete adapters at
  startup (`create_app`, CLI entrypoint) rather than constructing clients or
  connections inside core logic.
- **Atomic write boundaries:** ingestion and watcher control-plane writes run
  inside explicit SQLite transactions that roll back by default on failure;
  never scatter commits or advance watcher state after an incomplete step.
- **Three-layer validation:** syntax and bounds at the edge (Pydantic and CLI
  parsers), state preconditions in orchestration (`minos.store`,
  `minos.ingest`), business invariants in `minos.domain` and `minos.grouper`.
- **Read/write separation:** read-only reference search and HTTP views query
  `minos.store` directly rather than forcing reads through ingestion or write
  models.
- **Test gear and proportionality:** keep the bulk of deterministic behavior
  tests at the domain, grouper, and use-case seams without network or cloud
  access; prove SQL semantics, FTS5, and migrations against real disposable
  SQLite fixtures; do not add wrappers or layers that fail the deletion test.

## Tests

- Unit tests isolate deterministic behavior and failure cases without network
  or cloud access.
- Mutation tests target safety-critical decisions and invariants, not trivial
  accessors or generated models. No test-count or coverage-percentage target
  substitutes for evidence at the changed boundary.
- Integration tests exercise real component boundaries with bounded fixtures.
- A test earns its place when a plausible wrong change makes it fail for the
  reason it exists; follow the `test-audit` skill's test proof. Never add a
  `to_delete` marker; a marked test goes when its issue is done.
- `scripts/audit_ratchet.py check` runs as a pre-commit hook (CI runs the
  hooks) and counts comments in Python, SQL, JavaScript, HTML and CSS, and
  `to_delete` markers, per file; neither may rise. `apps/web/vendor/` is
  marked `linguist-vendored` and not counted. After a change that lowers a
  count, run `uv run python scripts/audit_ratchet.py update` and commit
  `.agents/audit-baseline.json`.
- Docker Compose exercises the same application artifacts and commands used on
  the Mikr.us production host. R2 object-store semantics (create-once writes,
  SHA-256 checksums, bucket locks) need evidence against a real R2 bucket.

## Operator Checks (Agents)

Production health, without credentials:

- `uv run python -m scripts.check_monitoring` reads the public Uptime Kuma
  status page and `/readyz`. Kuma sends every down state of the public edge,
  the RSK, BAW and NFZ watchers and the data update and activation runs to the
  owner's Telegram alert; this command is an agent's view of the same monitors.
  Exit 0 is healthy, 1 names each problem, including a Kuma that stopped
  checking (then no alert is sent), and 2 means the status page is unreachable:
  Kuma, the tunnel or the host is down, which Kuma cannot report itself.
  The public status page omits push messages, so the command names a monitor
  that is not up, not why: a watcher failure's reason is in the Telegram alert
  and in `minos watcher status <source> --json`. Work that waits for review
  while `data-update` stays up (`pending ...`) is not in its output either:
  read the processor's summary line on the host (`journalctl -u
  minos-processor.service`).
- Deeper state needs the host. `uv run python -m scripts.deploy_validation
  inspect` is read-only (identities, Compose SHA-256, memory, disk, container
  health and restart counts). When investigating a Cloudflare 520 after reading
  `docker logs` of `cloudflared`, `uv run python -m scripts.deploy_tunnel
  metrics` reads an allowlisted set of tunnel counters from `cloudflared`'s
  loopback `/metrics` through a short-lived unprivileged helper container
  (read-only, no host changes, counters reset when the tunnel is recreated;
  routine read-only like `inspect` unless restricted by the owner). Watcher
  status and bounded logs ([operations](docs/v0.0.1/operations.md#logging))
  need SSH over the tailnet.
  Read-only SSH needs no approval: `docker logs`, `docker ps`, `docker inspect
  --format` of state, health, image or restart fields, `journalctl`, `systemctl
  status` or `list-timers`, `free` and `df`. Environment variables,
  configuration, mounts, secret files and an unfiltered `docker inspect` are
  never routine; any command that changes the host is part of a release (below).
- Unit tests, fakes and the Docker smokes (`scripts/smoke_*_deploy.py`) prove
  the tools, never production health. An empty log or query through a filter is
  evidence only after the filter is shown to match running containers.

Releases ([validation deployment guide](docs/validation/validation-deploy.md)):

- `scripts/deploy_validation.py` releases the API, edge and reference bundle.
  Inputs: a reviewed revision on remote `main`, its successful publish run ID and
  the local bundle. The revision may be older than the newest commit of `main`, so
  merges go on while a release waits (#539), but not older than the live one; name
  `commits_behind_main` from `plan` in the approval request. Run the release from a
  checkout of that revision: other tool code is refused. `deploy_watcher` follows
  the same rules, `deploy_tunnel` and `deploy_kuma` need the newest commit.
  `plan` records the image digests, the bundle database SHA-256 and the live
  Compose SHA-256 in
  `test-output/validation-deploy/<revision>/plan.json`. `stage`, `activate` and
  `verify` follow (`deploy` runs all four). Activation starts the other API
  colour beside the live one, then retires the old colour; `rollback` restores
  the retained `validation-rollback/<revision>/compose.yaml`.
- `scripts/deploy_watcher.py`, `scripts/deploy_tunnel.py` and
  `scripts/deploy_kuma.py` release one service each: `plan`, `stage`,
  `activate`, then `rollback --plan` if needed. `deploy_tunnel` also releases
  the cloudflared configuration rendered from its template (#438).
- Every host-changing command holds `/opt/minos/.validation-deploy.lock`.
  Read-only: `inspect`, `deploy_tunnel metrics`, each tool's `plan`, and
  `prune` without `--apply`.
  Everything else changes the host, including `verify`, which writes a receipt.

Human gates:

- An agent runs a host-changing command only after the owner approves the
  release in chat. First list every command of that release in one message,
  with revisions and digests taken from command output; the approval covers
  those commands, their `verify` and `rollback`, and nothing after the
  release. An auto mode classifier denial cannot be approved in `/permissions`:
  after the owner's approval, retry once, and if it is still denied, ask the
  owner to run the remaining commands with `!` and read their output.
- Ansible playbooks run only when the owner authorises that exact run;
  `site.yml` never runs over the live validation deployment. Secret files,
  1Password items, the R2 key and Cloudflare or Tailscale settings change only
  at the owner's explicit request.

## Security And Privacy

- Never commit credentials, `.env` files, raw source data, or licensed
  generated artifacts.
- Local application secrets come from ignored `.env` files. Local cloud
  credentials stay in external profiles or keychains. Production secrets are
  host-managed files restricted to root and the required service UID or GID;
  recovery copies stay in the password manager. The bucket-scoped R2 watcher
  key never enters GitHub, `.env`, Git, or an image.
- Logs and error reports must not include raw medical queries, encounter data,
  credentials, signed URLs, headers, cookies, or local paths.
- Issue #6 downloads only explicitly allowlisted RSK bytes, initially the
  `00CD10` XML, while monitoring metadata for every returned HCD.
