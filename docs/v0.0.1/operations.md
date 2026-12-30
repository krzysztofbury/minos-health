# Operations

## Operating Model

One dedicated Mikr.us `3.0` host runs the public edge, API, watchers, scheduler,
self-hosted Uptime Kuma, and Cloudflare Tunnel through Docker Compose. The host
is replaceable, but it is not stateless: the watcher control SQLite database is
mutable and therefore receives consistent, tested R2 recovery images. Kuma also
has mutable `/app/data` and requires a separate stopped encrypted off-host
backup.

The target full-product system of record is Git, reviewed manifests, pinned
image digests, SHA-256-keyed R2 source snapshots, revision-numbered
control-database recovery images, and signed release and deployment records. A run is
not acknowledged as successful while the Mikr.us disk is the only copy of its
control metadata. As reconciled on 2026-10-11, the validation deployment records
exact API/edge/bundle identities and local/host activation receipts, but the
independently signed full-release manifest and off-host receipt chain remain
#41/#27 acceptance work. Recovery drills and representative host overlap evidence
remain #49/#42; the deployed validation stack is not proof of those gates.

### RSK Acquisition Modes

RSK `scheduled` and `catch_up` runs use daily acquisition semantics: they
archive the catalog and every returned HCD's `basic-info`, but download the
allowlisted `00CD10` XML only for a first observation, a selected identity or
file-set change. `weekly_verification` and `manual` runs always download and
re-hash the selected XML.

Before making a network request or a download decision, the collector validates
the persisted cursor's canonical full-state digest, exact catalog-to-resource
membership, normalized per-HCD metadata and digests, `00CD10` file-set link, and
semantic selected-file identity. Missing or inconsistent persisted state fails
closed as control-state corruption. It never forces a replacement download,
because doing so could hide local corruption and replace historical provenance
with current upstream state.

Each forced or changed download starts at byte zero, validates the declared and
received size, media type, XML completeness, and SHA-256, then archives an exact
post-download `00CD10` metadata refetch. Schema drift, duplicate UUIDs, ambiguous
selection, persistent rotation, malformed XML, and wrong media fail closed
without advancing observations or the source cursor. Bounded transport
failures, retryable HTTP statuses, and transient rotation enter the
source-neutral retry policy.

### RSK Registration And Scheduling

Registration is an explicit one-shot activation action, not watcher startup
side effect. The production Ansible activation invokes this command after
candidate preflight and promotion, and before starting the active watcher. It
uses `--no-deps`; local operators can run the equivalent command directly:

```text
docker compose --profile bootstrap run --rm watcher-bootstrap-rsk
```

Both local and rendered production Compose projects define this service under
the explicit `bootstrap` profile with the watcher's image, identity, secrets,
networks, and persistent paths. The active watcher and deployment services do
not depend on it, so ordinary `docker compose up` never performs registration.
Ansible calls the one-shot service as a separate fail-closed activation step.
It creates state only when source `rsk` is absent, treats an exact existing
registration as an idempotent no-op, and rejects disabled, customized, or
partial state without overwriting it.

The equivalent direct command is `minos watcher bootstrap-rsk` with the same
database, staging, archive, and canonical process-lock paths used by the watcher.
It atomically creates enabled source `rsk`, canonical watcher kind `rsk`, the
fully materialized default RSK configuration, daily `0 3 * * *` UTC polling,
and Sunday `0 4 * * 0` UTC forced verification. Both schedules use a 3600-second
misfire grace and the bounded 3-attempt, 0.5-to-30-second retry policy.

The command is idempotent only when configuration, enablement, schedule set,
cron expressions, misfire policy, and retry policy match exactly. It does not
reset due cursors. An operator-disabled source, custom configuration, custom
schedule, or partial registration causes a conflict and no write. Resolve such
state explicitly instead of rerunning bootstrap as a repair command.

Daily and weekly obligations have independent SQLite cursors. When both are
overdue, weekly verification has deterministic claim priority and daily remains
due. Startup drains at most the configured scheduler projection limit, then
stops; it does not poll in a busy loop. Overdue daily work reaches the collector
as `catch_up`, while overdue weekly work retains `weekly_verification` so the
forced re-download cannot be weakened by a restart. A claimed occurrence is
advanced before collection under the same fenced transaction. In-process retry
keeps the original mode; exhausted or stale claims are incidented and are not
immediately reclaimed, avoiding a failure loop.

A metadata rotation during transfer has a dedicated retryable outcome. The
orchestrator discards that attempt's staged control receipts and restarts from a
fresh catalog and all-HCD metadata snapshot. A stable retry may commit; repeated
rotation exhausts the configured bounded claim retry policy without partial
observations or cursor movement. Content-addressed bytes published before the
rotation check may remain as unreferenced immutable archive blobs.

Every RSK request receives connect, pool, write, and per-read HTTPX timeouts
bounded by the remaining claim deadline. The client checks the absolute
deadline before and after each streamed chunk, and the collector checks it
between parsing, archive publication, cursor and observation preparation, and
XML validation. Deadline exhaustion is retryable but cannot commit partial
state.

### Public Provenance Publication

Run reconciliation orders durable effects as: committed observation, verified
recovery image, `heartbeat_pending`, local public projection, then `successful`.
Publication failure leaves the run
`heartbeat_pending` and the previous generation active. A retry reuses or
validates the immutable generation and completes local finalization idempotently.
If interruption occurs after the symlink switch, the new generation may already
be active, but the run remains retryable until local finalization completes.
`heartbeat_pending` is retained as a compatibility name for this durable local
phase. It does not represent a monitoring request. After durable terminal
completion, the watcher makes a best-effort Uptime Kuma up or down push. A down
push for a failed run carries its failure reason (#425), for example
`collect failed: nfz:dane_gov_listing HTTP 503, attempt 2/3`, so the Telegram
alert itself names the phase, the step, the error class and the attempt (see
[reading a watcher failure](#reading-a-watcher-failure)). A failure outside a
run, such as reconciliation, still pushes `failed: <category>`, one of the fixed
run failure categories. Neither carries source text, URLs or exception
messages; the Kuma client rejects any other shape. Push failure never blocks or
changes the watcher result.

Startup first restores a missing or stale projection from the latest committed
RSK revision and then reconciles pending runs. A restored older control database
cannot silently replace a newer active public generation; automatic downgrade
is rejected for operator investigation. The public endpoint contains no
downloadable artifacts while `manifests/redistribution.json` has an empty
allowlist. Guarded application streaming is deferred until legal approval names
specific digests and an application endpoint exists.

An intentional reset uses the same control database and public directory as the
stopped watcher. Record the exact active revision and projection digest, build
and review the target digest from the selected recovery-reconciled revision,
then run:

```sh
minos watcher rebuild-public-rsk \
  --expected-current-revision <active-revision> \
  --expected-current-sha256 <active-projection-sha256> \
  --target-revision <target-revision> \
  --target-sha256 <reviewed-target-projection-sha256>
```

The command holds the watcher process lock and fails if either current fence is
stale, the target revision was not recovery reconciled, or rebuilt target bytes
do not match the reviewed digest. There is no unfenced or implicit downgrade.

## Asset Inventory

| Asset | Primary location | Recovery protection |
| --- | --- | --- |
| Source and manifests | Private GitHub repository | Git history and remote |
| Raw source snapshots | Private EU-jurisdiction R2 bucket `minos-archive` | SHA-256 keys, create-once writes, bucket lock refuses overwrite and delete for 365 days |
| Watcher control database | Mikr.us persistent volume | Locked revisioned R2 recovery images and restore drills |
| Sanitized public provenance | Dedicated host directory, watcher RW and edge RO | Current plus two prior immutable filesystem generations |
| Generated reference database | Private API image and data artifact | GHCR digest, checksum, reproducible build |
| Static web artifact | Private edge image and build artifact | GHCR digest, checksum, reproducible build |
| Watcher runtime | Private watcher image | GHCR digest and bounded release retention |
| `dane.gov.pl` proxy Worker | Cloudflare Workers, source in `infra/cloudflare/dane-gov-proxy/` | Redeploy from Git with the key from 1Password |
| RSK proxy Worker | Cloudflare Workers, source in `infra/cloudflare/rsk-proxy/` | Redeploy from Git with the key from 1Password |
| Uptime Kuma state | `/var/lib/minos/uptime-kuma`, mounted as `/app/data` | Complete stopped encrypted off-host backup; restore same pinned version first |
| Domain | Registrar | Lock, 2FA, auto-renewal, recovery codes |
| DNS and ingress | Cloudflare | Configuration record and recovery credentials |
| Host configuration | Git and Ansible | Reprovisioning test |
| Operator credentials | Password manager | Off-host recovery access |
| Release manifests | Private GitHub Releases and operator-only R2 prefix | Independent signature and immutable digest |
| Deployment receipts | Operator-only R2 prefix | Signed append-only chain with prior receipt |
| Trusted recovery inventories | `recovery-inventories/` R2 prefix and off-host recovery kit | Non-expiring signed chain and verification key |
| Trusted recovery copies | `trusted-recovery/` R2 prefix | Independently selected; bucket lock refuses overwrite and delete |

R2 tokens are bucket-scoped read/write, so deletion protection comes from the
bucket lock rules, not the token (#200). Minos keeps no Terraform state.

## Deployment

A deployment selects one signed compatible release manifest containing exact
API, edge, watcher, `cloudflared`, and dataset identities. It first quiesces
watcher dispatch, reconciles `committed` and `heartbeat_pending` runs, verifies a
pre-deploy recovery image, and runs the candidate watcher with scheduling
disabled against a disposable database copy. It then verifies:

1. Every image digest and architecture matches the release manifest.
2. `/readyz` succeeds through the public Cloudflare hostname.
3. A known exact-code search returns the expected dataset release.
4. A known normalized-text search returns the expected stable result.
5. Static assets match the recorded checksums.
6. Mobile and desktop browser flows render and perform a real search.
7. The pinned watcher UID/GID can access its volume and mounted secret files.
8. A disposable control-database copy upgrades supported older schemas to the
   candidate schema, then migration compatibility, an R2 native-checksum probe,
   and a recovery-image round trip succeed while dispatch remains paused.
9. The previous watcher stops. The candidate captures preactivation evidence,
   promotes the reviewed runtime, and applies the same tested migration to the
   quiesced live volume. The two watcher processes never own the volume
   concurrently. If the live schema changed and a later activation step fails,
   rescue preserves the candidate runtime and migrated database stopped rather
   than starting an older writer.
10. Activation bootstraps or validates canonical RSK registration, validates any
    existing public projection, runs one 900-second-bounded manual RSK canary,
    and requires its canonical public projection before active services start.
11. Container health, memory, disk, and error signals remain within recorded
    launch thresholds under representative traffic. The production edge must
    return HTTP 200 canonical JSON whose SHA-256 equals the validated current
    projection.
12. Uptime Kuma has no host port or Docker socket, the public status route was
    enabled only after private admin and 2FA setup, HTTP and RSK push monitors
    use reviewed notifications, and the public page contains coarse state only.
    From outside, every Kuma admin path on `status.minoshealth.pl` (`/socket.io`,
    `/dashboard`, `/setup`, `/api/push`, `/api/badge`, `/metrics`) redirects to
    Cloudflare Access, while `/` and the status-page reads return 200.

The first production deployments are explicit operator actions. Automation may
later execute the same bounded procedure over restricted SSH, but it must not
change the release selection rule or deploy mutable tags.

## Rollback

Rollback restores the previous complete compatible API, edge, watcher,
`cloudflared`, Uptime Kuma, and dataset digest set, not individual containers
selected independently. It does not rebuild, retag, mutate the reference
database, or follow `latest`.

After rollback, repeat readiness, static-integrity, browser, and known-search
tests through the public hostname. Preserve failed-version logs and release
metadata until the incident is understood. Do not let image cleanup remove the
current or prior compatible release.

The scheduler remains quiesced until the serving and watcher preflights pass.
Every supported control migration is tested first on a disposable copy. Before
the live migration, normal rescue may restore the prior compatible runtime.
After the live schema changes, automatic rollback to an older writer is
forbidden; preserve the promoted candidate and migrated database stopped for
explicit recovery.

Before the candidate canary commits, rollback may restore the verified
pre-deploy recovery image with the pinned ownership and modes. Once a candidate
run reaches `committed`, `heartbeat_pending`, or `successful`, never restore an
older database image. Roll back the containers against the current
backward-readable database, reconcile the run, and preserve its acknowledged
state. If writing the success receipt fails after the canary, keep dispatch
quiesced and retry that idempotent receipt; do not erase the canary.

## Control Database Recovery Images

The watcher creates recovery images with `sqlite3.Connection.backup()` rather
than copying the live database, WAL, or shared-memory files. Every restorable
transaction increments an embedded monotonic `state_revision`; a transaction
that advances source state creates a `run` recovery image before reporting
success. Scheduled `daily`, `weekly`, and `monthly` images provide longer
retention and do not require a currently committed run. Each image:

1. Runs `PRAGMA quick_check` on the live database.
2. Creates a consistent temporary SQLite copy through the backup API.
3. Runs `PRAGMA integrity_check` on the copy.
4. Verifies its embedded state revision, schema version, complete migration
   checksum set, and, for a `run` image, the expected committed run.
5. Computes its byte count and SHA-256.
6. Uploads it through single-part `PutObject` with exact `ContentLength`,
   Base64-encoded whole-object SHA-256 in `ChecksumSHA256`, and
   `If-None-Match: *` under one of these immutable grammars:
   `control-recovery/run/<20-digit-revision>/<sha256>.sqlite3`,
   `control-recovery/daily/<YYYY-MM-DD>/<revision>/<sha256>.sqlite3`,
   `control-recovery/weekly/<YYYY-Www>/<revision>/<sha256>.sqlite3`, or
   `control-recovery/monthly/<YYYY-MM>/<revision>/<sha256>.sqlite3`.
7. Performs `HeadObject` with checksum mode enabled against the derived requested
   key and compares byte count and native checksum after create, `412` or
   `409 ObjectLockedByBucketPolicy` (an existing locked key); any other `409`
   retries the bounded conditional operation. Multipart upload is
   prohibited for watcher-created recovery images.
8. For a run image, records `heartbeat_pending`, publishes the fenced sanitized
   public projection, and marks the run successful only after durable local
   finalization succeeds.
9. Removes the temporary local copy.

R2 lifecycle rules delete recovery images after 30 days for `run`, 31 days for
`daily`, 91 days for `weekly`, and 400 days for `monthly`; R2 bucket lock rules
with the same ages refuse any earlier overwrite or delete, so every image is
immutable for its whole retained life. Lifecycle deletion is asynchronous and
has no guaranteed physical deadline, so these are deletion-eligibility
thresholds rather than hard maximum retention bounds. A seven-day
incomplete-multipart abort remains defense in depth for operator tooling. Raw
source blobs never expire and are locked indefinitely. Recovery images contain no credentials,
signed URLs, medical queries, encounter payloads, or patient data.

Recovery paginates the class prefixes within configured maximum object counts
derived from schedule frequency and retention; exceeding a bound stops automatic
selection for operator investigation rather than truncating candidates. It sorts
valid candidates by embedded `(state_revision, created_at, class_rank, sha256)`,
where `run > daily > weekly > monthly`, then
verifies key grammar, native R2 SHA-256, byte count, embedded metadata, complete
migration checksums, and SQLite integrity in descending order. A successfully
uploaded object is the completion record; partial PUTs never become visible.

These checks prove integrity, not that an authorized but compromised watcher
wrote honest state. At least weekly, and also at deployment, key rotation, and
recovery drills, an operator command selects one verified recovery image, copies
it conditionally with the operator identity to
`trusted-recovery/<20-digit-sequence>/<sha256>.sqlite3`, and verifies the copy.
It then signs an inventory containing that key, checksum, revision, R2
`LastModified`, sequence, and prior-inventory digest, and writes it
conditionally to `recovery-inventories/<20-digit-sequence>.json`. The command
derives the next sequence from the fully verified unique inventory head, creates
the sequence-only key with `If-None-Match: *`, accepts `412` (or the bucket
lock's `409 ObjectLockedByBucketPolicy`) only for an exact idempotent byte
match, then relists and rejects gaps, duplicate sequences, bad links, or
multiple heads. An unused concurrent trusted copy is an orphan and is
never selected. R2 `CopyObject` ignores `If-None-Match`, so the copy is a
download pinned to the source ETag and verified against its SHA-256, then a
create-once upload with that checksum. Trusted database copies are locked and
then deleted after 400 days. The small signed inventory objects are locked
indefinitely and never expire, so their chain remains verifiable from sequence
one. The
public verification key and latest trusted inventory also belong in the off-host
recovery kit; the signing key never enters Mikr.us. Operators detect a missed
weekly cadence from the read-only watcher status during routine review.

Ordinary host-loss recovery may use the newest valid watcher-created recovery
image. If host or watcher-key compromise is suspected, automatic newest-image
selection is forbidden: rotate the key, establish a cutoff from external
evidence, verify the signed inventory chain, and restore only its operator-
copied pre-cutoff image.
This deliberately accepts the older compromise-recovery point rather than
treating attacker-created high revisions as trusted.

## Release And Deployment Records

Signed release envelopes use the sequence-free conditional key
`release-manifests/<tag>.json`. Successful deployment receipts use
`deployment-receipts/<20-digit-sequence>.json` and contain their
sequence, prior receipt digest, release-manifest digest, pre-deploy recovery
image, operator, host, time, rollback compatibility, and verification evidence.
The operator creates both conditionally; the watcher cannot access these
prefixes. Repository immutable releases must be enabled and verified, but the
signed R2 manifest is the recovery authority.

Each receipt writer derives the next sequence from the verified unique head and
uses `If-None-Match: *` on that sequence-only key. A `412` is an idempotent retry
only when the stored bytes match exactly. After every write, relist within the
asserted bound, verify every signature and digest link from sequence one, and
require exactly one highest chain head. Missing links, bad prior digests, or any
conflicting sequence fail closed immediately. Receipt objects do not expire.

## Recovery

### Mikr.us Host Loss

1. Obtain a replacement dedicated Mikr.us `3.0` host.
2. Verify SSH host identity and apply the reviewed Ansible configuration.
3. Install fresh service-restricted Cloudflare and R2 secret files plus the
   root-owned GHCR Docker credential.
4. Verify the unique signed deployment-receipt chain head and its signed release
   manifest, then pull the exact current API, edge, watcher, and `cloudflared`
   digests.
5. Select the newest valid control-database recovery image under the ordinary or
   suspected-compromise rules above with the operator identity, not the watcher
   key.
6. Verify its signature coverage when required, ETag-pinned bytes, checksum, embedded
   revision and migration set, and integrity before placing it on the persistent
   volume with the pinned watcher ownership and modes.
7. Start Compose without public ingress and verify internal readiness, source
   schedules, known searches, the restored Uptime Kuma data against the same
   pinned version, and the installed watcher target document.
8. Start `cloudflared`, then verify TLS, readiness, mobile and desktop rendering,
   known searches, the coarse public status page, notification delivery,
   read-only watcher status, and bounded local watcher logs.

### Control Database Corruption

Stop the watcher before recovery. Preserve the corrupt database and WAL files
for investigation, then restore the newest trusted revision under the selection
and compromise rules above. Runs whose recovery images were not durably verified
were never acknowledged as successful and must be retried or investigated. An
orphaned raw blob alone cannot reconstruct its lost source relationship or
observation time. Never create missing history by substituting a current
upstream response for an earlier observation.

### Raw Snapshot Loss

R2 has no object versions; bucket lock rules refuse overwriting or deleting a
raw blob, and every read verifies the SHA-256 in its key. The watcher token is
bucket-scoped read/write but cannot change lock or lifecycle rules, which need a
Cloudflare account administrator. R2 is the only raw-snapshot provider, so a
complete Cloudflare account compromise remains a documented residual risk.

### GHCR Loss

Rebuild only from the exact source snapshot, source commit, toolchain, and
manifest recorded for the release. If the output does not match the expected
logical data and checksums, treat it as a new candidate requiring full review
rather than silently substituting it.

### Domain Or Tunnel Loss

Recover the registrar and Cloudflare accounts through stored recovery material.
Restore the tunnel route and DNS from the recorded configuration, verify DNSSEC,
and then repeat public TLS, browser, and known-search checks. Do not change
nameservers during an unrelated application incident unless DNS is proven to be
the failing boundary.

### Uptime Kuma Backup And Restore

Uptime Kuma data can contain the admin credential state, notification
credentials, and watcher push tokens. Back up the complete `/app/data` tree,
which is `/var/lib/minos/uptime-kuma` on the host, only while Kuma is stopped:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  stop uptime-kuma
```

Keep the service stopped until the complete directory has been archived,
encrypted, transferred off-host, and checked. Never copy the live SQLite
database, WAL, or shared-memory files. Restore the same pinned version first:
Uptime Kuma 2.5.13, official MIT `slim-rootless` on `linux/amd64`, digest
`sha256:fcd08ebd043fbd3ab05a5d58d908d64fe72d05afab67aa0616aa7e623c4bd227`.
Ansible refuses an image change while preserved data exists. A Kuma upgrade
goes through `scripts.deploy_kuma` (#274), which stops Kuma, keeps a stopped
copy of this directory and restores it on recovery or rollback; refresh the
off-host backup after the upgrade.

On 2026-09-23 an isolated restore of the refreshed 1Password Document used a
disposable local Docker volume, the same pinned image and UID `10003`, no
network, and no published port. The restored service became healthy and served
the status page; the temporary container and volume were removed. This does not
replace the pending complete empty-host Mikr.us recovery drill.

## Recovery Drills

Before `v0.0.1`, perform and time at least:

- restoration and integrity verification of a control-database R2 recovery
  image, including the suspected-compromise signed-inventory path;
- reconstruction of a generated database from pinned raw snapshots;
- complete Compose deployment to an empty `linux/amd64` host;
- rollback to the prior compatible API, edge, watcher, `cloudflared`, and
  Uptime Kuma and dataset digest set;
- restore of a complete encrypted Uptime Kuma `/app/data` backup against the
  same pinned image before testing any migration;
- recovery of registrar, Cloudflare, GHCR, and SSH access without relying
  on an active developer laptop.

Documentation alone is not a tested backup. Record observed recovery time and
every unresolved manual step.

## MCP For Agents (#216)

`https://minoshealth.pl/mcp` serves the public MCP tools from the reference
API; `/dla-agentow` documents them. It has no key and no state. The edge
limits each client to 60 requests per minute (burst 30) by
`CF-Connecting-IP`; a client above it gets HTTP 429, and a busy API pool gives
the `BUSY` tool error. `deploy_validation verify` lists the twelve tools and
runs one `search_codes` call at the full limit of 20 hits, and it fails on any
dictionary status other than `ok` or `no_results` or when ICD-10 finds nothing
(#294). To take MCP offline without a release, add a
Cloudflare WAF rule that blocks `/mcp`; the website is unaffected. A quick
check from the workstation:
`claude mcp add --transport http minos-health https://minoshealth.pl/mcp`.

### Daily MCP Usage (#463)

The API counts MCP sessions and tool calls per Polish calendar day. Read the
last 30 days with counts (`--days N` for more, `--json` for a machine) on the
host, in whichever API colour is live:

```sh
docker exec "$(docker ps --quiet \
  --filter label=com.docker.compose.project=minos --filter name=reference-api)" \
  /build/.venv/bin/minos mcp-usage
```

```text
2026-12-21  sessions 1  calls 3  errors 1
  get_code  calls 1  errors 1
  search_codes  calls 2  errors 0
```

- `errors` counts calls answered with an error code (such as `NOT_FOUND` or
  `BUSY`) or cut off before an answer. A request the MCP protocol layer rejects
  before it names a tool is not counted.
- `sessions` counts accepted opening handshakes (`initialize`, or
  `server/discover` in newer clients). The server is stateless and does not
  require one, so calls without a session are normal, and one client may open
  many. It is not a number of users.
- `(unknown)` collects calls that name no Minos tool; the name sent is not
  stored. Nothing else is either: no arguments, answers, addresses or clients.
- Each `deploy_validation verify` adds one `search_codes` and one `get_code`
  call and no session. After a release, those two calls are the check that
  counting works: wait 30 seconds after `verify`, then read today's row.

The file is `/opt/minos/usage/mcp-usage.sqlite3`, the only path the API can
write besides its `/tmp`. Activation creates the directory (mode `0700`, UID
10004), or repairs its owner and mode, and mounts it into every colour, so
counts survive restarts and colour switches. The API writes every 30 seconds
and at a normal stop; a killed process loses at most the calls since its last
write. A failed write logs `mcp_usage_write_failed`, keeps the counts for the
next attempt and never fails a call. There is no backup: losing the host loses
the history. The command exits 1 when the file is missing, which is also the
state before the first write after the first release with this counter. A
rollback to a release before it stops counting and keeps the file.

Without the counter, Cloudflare gives a rough answer: in the dashboard, open
Security Analytics for the zone and filter the path to equal `/mcp`. Cloudflare
documents it for every plan, Free included, with up to 31 days of history
(checked 2026-12-22; the zone's own dashboard was not opened). It counts HTTP
requests from sampled data, listings and handshakes included, so it cannot tell
tools, calls or errors apart. The path filter of HTTP Traffic analytics needs
Pro or higher.

### MCP Registry Listing (#264)

The official MCP Registry lists the server as `pl.minoshealth/mcp` from the
root `server.json`: one Streamable HTTP remote, no packages. The registry
stores only that metadata, so a deployment never needs a new listing. Publish
again only when `server.json` changes, with its `version` raised together with
`VERSION` in `src/minos/http/mcp.py` (a test keeps them equal, and the registry
refuses a version it already has). CI runs `mcp-publisher validate` on every
change. The listing names `https://minoshealth.pl/icon-512.png`; publish a
listing with a new icon only after the deployment that serves it.

The namespace is proven by DNS: an Ed25519 public key in a TXT record at the
`minoshealth.pl` apex. The private key lives only in the password manager, as
the document `minos-mcp-registry-key`; no CI job, secret or host holds it.

One-time setup on the workstation:

```bash
umask 077
key_dir=$(mktemp -d)
openssl genpkey -algorithm Ed25519 -out "$key_dir/key.pem"
op document create "$key_dir/key.pem" --title minos-mcp-registry-key
openssl pkey -in "$key_dir/key.pem" -pubout -outform DER | tail -c 32 | base64
rm -rf "$key_dir"
```

Add the printed public key as a DNS-only TXT record on the apex, next to the
existing records: `v=MCPv1; k=ed25519; p=<public key>`.

Publish, with `mcp-publisher` from the version CI pins, verified with cosign
as the CI step does:

```bash
mcp-publisher login dns --domain minoshealth.pl --private-key "$(op document get minos-mcp-registry-key \
  | openssl pkey -noout -text | grep -A3 'priv:' | tail -n +2 | tr -d ' :\n')"
mcp-publisher publish server.json
mcp-publisher logout
curl -fsS 'https://registry.modelcontextprotocol.io/v0.1/servers?search=pl.minoshealth' \
  | jq '.servers[] | (.server | {name, version, remotes})
      + {isLatest: ._meta."io.modelcontextprotocol.registry/official".isLatest}'
```

The key is a command argument for the length of the login, visible to local
processes of the same user. Each remote URL can belong to one registry name
only; retiring the listing means deprecating this version, not renaming it.
Registry clients and aggregators read the listing; the tool catalog they show
comes from the live `tools/list`.

`tests/golden/mcp-tools.json` is the reviewed copy of that `tools/list`
(names, titles, descriptions, schemas, annotations; #285). A test fails on any
difference, so a description or schema edit shows up in review; after a
deliberate change, regenerate it with
`MINOS_UPDATE_MCP_SNAPSHOT=1 uv run pytest tests/integration/test_mcp.py -k snapshot`
and commit it with the change.

### MCP Directories (#466)

Checked on 2026-12-22. The official registry feeds some directories by itself;
for the others the table says what an owner can do. Submit the values of
`server.json` (name, title, description, URL, icon) unchanged, with
`https://minoshealth.pl/dla-agentow` as the documentation link.

| Directory | State on 2026-12-22 | How the listing is kept |
| --- | --- | --- |
| [Glama](https://glama.ai/mcp/connectors/pl.minoshealth/mcp) | Listed, ownership verified, 12 tools | Imports the registry hourly and tests the endpoint. Ownership rests on the TXT record `_glama-claim.minoshealth.pl`: Glama rereads it daily and drops the claim seven days after it disappears. |
| [MCPHub](https://www.mcphub.app/registry/pl-minoshealth/mcp) | Listed, 1.1.0 | Copies the registry. |
| [PulseMCP](https://www.pulsemcp.com/submit) | Not listed; submissions paused | Says it will pick up registry entries once it reopens. |
| [GitHub MCP Registry](https://github.com/mcp) | Not listed | Curated by hand. Ask once in [discussion 1257](https://github.com/github/github-mcp-server/discussions/1257); later versions should then sync from the registry. |
| [mcpservers.org](https://mcpservers.org/submit) | No listing seen; search by hand before submitting | Free form with a contact email, reviewed within two weeks. |
| [Smithery](https://smithery.ai/servers) | Not listed | A curated, non-proxied directory since its proxy and accounts [shut down](https://smithery.ai/future) on 2026-10-31. No self-service submission found. |
| [mcp.so](https://mcp.so/submit) | Not listed | The submit form offers paid packages only, from 69 USD. |

Recheck after publishing a new listing version: the registry query above shows
the new version with `isLatest: true`, and the Glama page shows the same
description and the tools of the live `tools/list`.

## Logging

Watcher lifecycle and RSK transport events use allowlisted Loguru fields. Docker
retains stdout and stderr with its bounded `local` driver; a dedicated production
JSON sink and application-wide logging configuration remain future work.
Loguru's default format prints only the message, so a bound field reaches
Docker's log only when the message text names it, as the failed run lines under
[reading a watcher failure](#reading-a-watcher-failure) do.
Libraries and domain code must not serialize arbitrary request, response, or
exception objects.

Application logs may contain:

- timestamp and severity;
- request, run, or trace ID;
- route template, watcher source ID, and run mode;
- status class or bounded error category;
- for a failed watcher run, its phase, step, error class, HTTP status code,
  upstream host name and attempt number;
- bounded duration and result count;
- dataset, application, and watcher release identities.

Application logs must not contain:

- raw URL query values or medical terms;
- encounter payloads or grouping content;
- request headers, cookies, authorization values, or signed URLs;
- patient data, prescriptions, source bytes, credentials, or local paths;
- arbitrary upstream response objects or public stack traces.

Docker uses the bounded `local` log driver. The initial limit is three 10 MB
files per service and must be verified after representative watcher and API
traffic. Cloudflare access logging and analytics remain disabled until a privacy
review addresses client identifiers and medical terms in URLs. Direct Plausible
pageviews, their aggregate engagement duration and scroll depth, and the seven
opinion box events (#462) are the only active public analytics. They use no cookies or custom properties; custom events
require an explicit event and property allowlist.

CloudWatch is not used for the Mikr.us runtime. A future external error service
requires explicit event allowlisting, bounded retention, and a privacy review.

Inspect all watcher sources or one source through the read-only status command:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher status --json
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher status rsk --json
```

The NFZ watcher opens `nfz_detail_changed` (an order),
`nfz_signal_bytes_changed` (news or a draft order) and `nfz_jgp_detail_changed`
(a JGP notice) only when the content of the page changed
([what counts](data-sources.md#nfz-grouper-algorithm-and-operational-guidance)).
Show the open incidents of a source, with the old and new text of the changed
pages, optionally of one `--category`:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher review-incidents nfz
```

The command reads the database read-only and shows ten incidents, oldest first,
in the order in which `resolve-incidents` closes them. When more are open, it
ends with the `--offset` that shows the next ten. So with the same `--category`,
every incident that `resolve-incidents` would close can be read first.

For a changed page it prints one line per removed (`-`) or added (`+`) title,
date, file, link or sentence; for an incident without stored text it says so. The
text comes from the control database, which keeps a page's content only when it is
first seen or changes: at most 64 KiB per page and 768 KiB per run, and the
command says when a page was cut. Incidents, status, logs, alerts and the public
projection hold no page text.

The first run of a watcher that compares content has no earlier text. It records
the content of every page without an incident per page, and opens one
`nfz_content_baseline` incident with the addresses of the pages whose bytes
changed since the run before: check those by hand once. A known page which that
run did not read gets the same treatment when a later run first reads it, so a
later run can open another `nfz_content_baseline` incident. Incidents from before
the first run have no stored text; close them with `--created-before` that run.
The cursor format did not change, so an older watcher runs on the same database
after a rollback. It compares whole pages again, and the next newer watcher still
reports content that changed in between.

An incident stays open until the owner closes it after review. Close one
source's open incidents of one category, oldest first and at most 1000 per call,
optionally only those created at or before a UTC time; `--dry-run` reports what
would close. Each call that closes anything writes one `incidents_resolved`
audit event:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher resolve-incidents nfz \
  --category collection_failure --created-before 2026-11-10T10:30:00Z --dry-run
```

Run it only inside the live watcher container. Opening the control database
applies the image's schema migrations, so a newer image would migrate the live
database under the running watcher. It needs no process lock: SQLite's writer
lock orders it with the watcher, and a busy database fails the call after 5 s
without changing anything.

### Reading A Watcher Failure

A failed run (#425) records one reason in three places: the `Watcher run
failed` log line (or `Watcher run expired`, `Watcher run finalization failed`),
the run's incident details and the Kuma down push. The log line also names the
source and run ID, and writes an unknown `http_status` or `host` as `-` (#455).
One line from `docker logs` output, here from a run without network access:

```text
2026-12-24 10:08:22.150 +00:00 | ERROR    | minos.ingest.watchers.orchestrator:_abort_running_claim:456 - Watcher run failed: source_id=nfz run_id=854e9c0bdce5463c9f7d093f8a1c5a6c phase=collect step=nfz:listing error_class=connection_failed http_status=- host=www.nfz.gov.pl attempt=3/3
```

A `Watcher run reconciliation failed` line (a committed run whose publication
or recovery step failed) names only the source, run ID and phase. All three
places carry these fields of a failed run:

| Field | Meaning |
| --- | --- |
| `phase` | Where the run stopped: `collect`, `archive`, `commit`, `load_state`, `retry_deadline`, `retry_wait` or `collector_dispatch` |
| `step` | The endpoint group the collector was calling, `<collector>:<group>`, for example `nfz:listing`, `nfz:baw_order_detail`, `nfz:dane_gov_listing`, `nfz:dane_gov_report`, `baw:file_download` or `rsk:product_download`; `<source>:<phase>` when no group was marked yet |
| `error_class` | `timeout`, `connection_refused`, `connection_failed`, `tls`, `http_status`, `source_refused` (an HTML page where RSK serves only data: a block or load balancer page, not a changed format), `parse_error` (the answer broke the source contract), `archive`, `state` (control database), `deadline` (claim retry budget) or `runtime` |
| `http_status` | The rejected HTTP status code when `error_class` is `http_status`, else null; only the step's latest response counts, so a 503 followed by a successful retry never names a later parse, archive or state failure |
| `host` | The host name of the failing request, never a path, query or Worker host; null when unknown |
| `attempt`, `max_attempts` | The in-run attempt that failed and the run's retry policy limit |

A `timeout`, refused connection, TLS failure, `source_refused` or 408, 429 and
5xx status is retried inside the run, so it usually reports `attempt <max>/<max>`,
as does the `dane.gov.pl` 400 for a broken search; a `parse_error` or another
status fails on `attempt 1`. The durable schedule then retries the run later, so
one outage is several failed runs.

`minos watcher status <source> --json` shows, per source, `latest_failure`
(the newest failed or expired run with its times, `error_category` and the
fields above; null fields for a run recorded before #425) and `open_outage`:
null after a successful run, otherwise `began_at`, when the first failed run
since the last success started, and `failed_runs`, how many runs have failed
since. A `jgp_statistics_unreachable` incident also records the
`error_class`, `http_status` and `host` of the dane.gov.pl read it tolerated,
a `jgp_statistics_file_unavailable` incident those of a monthly report file with its
month, and a `rsk_icd9_crosscheck_unreachable` incident those of the RSK read.

Read a bounded recent log window from the host-local Docker log store:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  logs --since 24h --tail 500 --timestamps watcher
```

For direct local development, use
`uv run minos watcher status [SOURCE_ID] --database
.minos/control/control.sqlite3 --json`.
The status path opens SQLite read-only and reports bounded schedules, recent
runs and changes, open incidents, and verified downloaded products without raw
source payloads or credentials. Confirm the container is running before treating
empty log output as evidence. Self-hosted Uptime Kuma adds coarse public state
and notifications, but runs on this same host. It cannot detect or notify for a
total Mikr.us host, network, or power outage. This limitation is accepted for
now.

## Secrets And Configuration

Local development uses ignored `.env` files based on `.env.example`. Local
cloud credentials stay in external profiles or keychains.

Production uses host-managed secret files readable only by root and the numeric
UID or GID of the required service. Ansible creates service-specific directories
and Compose mounts each file read-only into only that container:

- Cloudflare Tunnel credential for `cloudflared`;
- bucket-scoped R2 access key for the watcher (S3-compatible credential file);
- Uptime Kuma target JSON for the watcher, containing only version, source IDs,
  and 32-character alphanumeric push tokens;
- the shared key of the `dane.gov.pl` proxy Worker for the watcher, which a
  watcher release installs rather than Ansible (see
  [Polish egress](#polish-egress-for-danegovpl-349)), and the separate key of
  the [RSK proxy Worker](#polish-egress-for-rsk-510), installed the same way;
- a separate bucket-scoped R2 key and a `data-update`/`data-activation` Kuma
  target for the data-update processor, in `/etc/minos/processor`, mode `0440`
  root:`minos-processor` (see [the processor setup](#data-update-processor-setup)).

The production target schema is exactly
`{"version":1,"sources":{"rsk":"<32-character-alphanumeric-token>"}}`.
An empty `sources` mapping is allowed only during bootstrap while
`watcher_uptime_kuma_required=false`. Supply the file to Ansible through
`watcher_uptime_kuma_targets_source` from a mode-`0400` or mode-`0600` regular
file outside the repository. Set `watcher_uptime_kuma_required=true` only after
the corresponding push monitor exists.

The GHCR package-read token belongs in the root-owned host Docker credential
store for image pulls and is not mounted into a container.

The recovery copies, SSH material, registrar credentials, and emergency access
stay in the password manager. Secret values never enter `.env`, GitHub Actions,
Compose YAML, images, or logs. Non-secret endpoints, bucket names, timeouts, and
release digests remain normal configuration.

GitHub Actions stores no object-store credential. The Mikr.us R2 key
(`minos-r2-watcher` in the MinosHealth vault) is limited to the `minos-archive`
bucket, relies on bucket lock rules for no-delete, is installed outside the
repository, and is rotated immediately after any suspected exposure. Operator
work uses the separate `minos-r2-operator` key.

### Polish Egress For dane.gov.pl (#349)

`dane.gov.pl` answers only Polish addresses, so the watcher reads the NFZ
dataset 2581 listing and its monthly report files (#365) through the `minos-dane-gov` Cloudflare Worker
(`infra/cloudflare/dane-gov-proxy/`). Without proxy configuration the watcher
calls `dane.gov.pl` directly, as local runs and tests do.

- The Worker answers only
  `GET /1.4/datasets/2581/resources?per_page=20&sort=-data_date`, its
  numbered pages `&page=1` through `&page=20` (#369) and
  `GET /media/resources/<YYYYMMDD>/raport_SZP_i_kardiologia_<year>_<month>.xml`
  without a query (#365), carrying
  `x-minos-proxy-key`. A missing or wrong key gets 403, checked first, and any
  other method, path or query 404; neither makes an upstream call. The watcher
  treats 403 and 404 for the listing as source drift: the NFZ run fails at once,
  without the 7-day grace, because only the owner can fix a key or a route.
- A report (about 57 MB) is streamed, never held in the Worker. The 20-second limit
  covers only the start of the answer; the watcher ends a slow download after 240
  seconds, earlier when the run's claim is short, and starts none that would leave
  the run under 180 seconds to archive and commit. A stated length over 128 MiB gets
  502. The Worker also counts streamed bytes and stops past 128 MiB when
  `content-length` is missing, malformed or understated, and the watcher stops
  past the listed size.
- A failed report download never fails the run. The run records a
  `jgp_statistics_file_unavailable` incident with the month and the reason, repeated
  every 7 days while it lasts, and logs `jgp_statistics_file_failed` on each attempt.
  A Worker without this rule answers 404 for a report: deploy it before the watcher.
- The key is 32 to 256 characters from `A-Z`, `a-z`, `0-9`, `-` and `_`, for
  example `openssl rand -base64 48 | tr '+/' '-_' | tr -d '=\n'`. It lives in
  exactly three places: the 1Password document
  `minos-production-watcher-dane-gov-proxy-key` in the MinosHealth vault, the
  Worker secret `PROXY_KEY`, and the host file
  `/etc/minos/watcher/dane-gov/proxy-key` (root and the watcher secrets group,
  mode `0440`, like the R2 key), mounted read-only at
  `/run/secrets/dane-gov-proxy-key`. The watcher reads it once at start.
- The watcher environment names only the Worker origin
  (`MINOS_WATCHER_DANE_GOV_PROXY_ORIGIN`, a bare HTTPS origin) and the key
  file (`MINOS_WATCHER_DANE_GOV_PROXY_KEY_FILE`): both or neither. Prefer a
  route on the project's own zone to a `*.workers.dev` hostname, which carries
  the Cloudflare account subdomain. No watcher error names the key, its file or
  the Worker hostname.
- Every Worker answer carries `x-minos-colo`, the Cloudflare location that ran
  it, and `cache-control: no-store, no-transform`. The watcher refuses a 200
  without a valid location, and the `jgp_statistics_report` observation
  records `fetched_via: {"proxy": "cloudflare_worker", "colo": "WAW"}`.
- The Worker calls `dane.gov.pl` only from the locations in its
  `ALLOWED_COLOS` variable (`WAW,HEL`). Elsewhere it answers 503 at once. An
  upstream timeout (20 seconds) or network error answers 504. For the listing the
  watcher treats both as the `jgp_statistics_unreachable` outage with its 7-day grace.
- The Worker passes on a 400 from `dane.gov.pl`. When its body is the publisher's
  `all shards failed` error document, the search behind the listing is broken and
  the watcher treats it as the same outage; the incident then shows
  `http_status` 400 (#520). Another 400 fails the NFZ run at once. When the
  search works, page 0, a non-numeric page or a bad page size gets 422 and an
  unknown sort field 200, but a page far past the end (`page=100000`) gets this
  same document. The watcher cannot ask for that page: the client and the Worker
  stop at page 20 (checked on 2026-12-24).

When that incident opens while the proxy is configured, run the smoke below
and read `x-minos-colo`. If it is outside `ALLOWED_COLOS`, Cloudflare moved the
host's traffic. Check whether `dane.gov.pl` answers from the new location by
adding it to `ALLOWED_COLOS` and calling again. If it refuses, open an issue for
another Polish egress before the grace ends. Workers placement cannot pin a
Cloudflare city (its hints name cloud regions or probe a host), so it is not
used.

Deploy or change the Worker only on the owner's request, from a workstation
logged in with `wrangler login`. The route is given on the command line and
never committed (`wrangler.toml` sets `workers_dev = false`; a `*.workers.dev`
origin would need it set to `true`):

```sh
cd infra/cloudflare/dane-gov-proxy
npx wrangler@4 secret put PROXY_KEY   # paste the key at the prompt
npx wrangler@4 deploy --route '<worker-host>/*'
```

Smoke the Worker from the production host before the watcher release, which
is when the host key file first exists. Run it from the workstation with the
key file the release will use (`<tmp>/dane-gov-proxy-key`, from 1Password,
mode `0600`). curl runs on the host, so the Worker sees the host's Cloudflare
location; the key travels over SSH on standard input, never in arguments, and
nothing is written on the host:

```sh
host='root@minos-production.tailf879de.ts.net'
ssh_host() {
  ssh -i ~/.ssh/minos_mikrus_ed25519 -o IdentitiesOnly=yes \
    -o UserKnownHostsFile=infra/ansible/known_hosts "$host" "$@"
}
url='https://<worker-host>/1.4/datasets/2581/resources?per_page=20&sort=-data_date'
key_header() {
  printf 'header = "x-minos-proxy-key: %s"\n' "$(cat <tmp>/dane-gov-proxy-key)"
}
ssh_host "curl -sS -o /dev/null -w '%{http_code}\n' '$url'" </dev/null  # 403
key_header | ssh_host "curl -sS -K - -o /dev/null -w '%{http_code}\n' \
  'https://<worker-host>/1.4/datasets'"                                # 404
key_header | ssh_host "curl -sS -K - -D /dev/stderr -o /dev/null \
  -H 'accept-encoding: identity' '$url' 2>&1 \
  | grep -iE '^(HTTP|x-minos-colo|content-encoding)'"
```

For the report files (#365), run the last command again with a report's address as
`url`, `https://<worker-host>/media/resources/20261214/raport_SZP_i_kardiologia_2026_10.xml`,
and `-w '%{size_download} %{time_total}\n'` added to curl; `grep` must let that
line through (`|^[0-9]+ `). It must download 57,365,255 bytes without hitting the
Worker's CPU limit (10 ms on Workers Free).

Expect 200, an allowlisted `x-minos-colo` (`WAW` or `HEL`) and no
`content-encoding`. The watcher validates the body on its next NFZ run. The
watcher release that installs the key and origin is in the
[deployment guide](../validation/validation-deploy.md#danegovpl-egress-349).
After it, check that the next NFZ run is green with
`minos watcher status nfz --json`; a read through the Worker also clears the
statistics cursor's `unreachable_since`.

Release the watcher that captures reports (#365) only after the Worker has answered the
October 2026 report from the host correctly: 200, an allowlisted `x-minos-colo`, no
`content-encoding` and 57,365,255 bytes. The release is forward only. From its first
completed NFZ run that reads the listing, with or without a capture, an older watcher
image does not start at all, so RSK and BAW stop with NFZ. `deploy_watcher rollback`,
and the automatic rollback of a failed activation, restore Compose and keys, not the
control database. When a download fails after the release, fix forward (the Worker, or
a new watcher release); never roll the watcher back. The API and the edge cannot go back
past #532 (`fb5db9b`) either once the new watcher has published: an older API,
processor and `sources.js` refuse the second report and `capture`, so `/zrodla` and
the processor would stop.

First rollout (2026-11-13 and 14): the Worker runs on the route
`dane-gov.minoshealth.pl/*`, which the zone's existing proxied wildcard record
covered without a DNS change. The host smoke returned 403, 404, and 200 from
`WAW` with 20 report resources (44,245 bytes). Watcher release `f1737733`
activated at 19:17:44Z, and the next scheduled NFZ run (2026-11-14 04:00 UTC)
recorded `fetched_via: {"proxy": "cloudflare_worker", "colo": "WAW"}` and
cleared `unreachable_since`.

On 2026-11-27 Cloudflare moved the production host's Worker traffic from `WAW`
to `HEL`; the Worker rejected `HEL` with 503, and after the 7-day grace expired
on 2026-12-04 the NFZ watcher failed hourly. On 2026-12-08 direct probes from
the Finnish production host confirmed `dane.gov.pl` answered 200 again, so
`HEL` was added to `ALLOWED_COLOS` (`WAW,HEL`).

The key file is installed only by a watcher release, and `deploy_watcher`
refuses an image the watcher already runs, so a rotation rides on the next
watcher release from a new `main` commit. To rotate, generate a new key, store
it in 1Password, put it as the Worker secret, and run that release with the
new key file; NFZ runs between the two fail with 403. After a suspected
exposure, replace the Worker secret at once even before a release is ready:
the 403 failures until the release are the price of closing the Worker.

### Polish Egress For RSK (#510)

RSK refuses foreign addresses with an HTML page, so the RSK watcher and the
ICD-9 cross-check of the NFZ watcher read it through the `minos-rsk` Worker
(`infra/cloudflare/rsk-proxy/`). Without proxy configuration they call RSK
directly. It works like the
[`dane.gov.pl` Worker](#polish-egress-for-danegovpl-349); this section names the
differences.

- It answers only `GET` of `/api/rsk/resource/role/UZYNLG`,
  `/api/rsk/resource/basic-info/<six characters>` and
  `/api/rsk/file/get/<UUID>`, without a query. A missing or wrong key gets 403
  and anything else 404, without a call to RSK; the watcher fails at once on
  both, because only the owner can fix them.
- Its own key, with the same alphabet and length, lives in the 1Password document
  `minos-production-watcher-rsk-proxy-key`, the Worker secret `PROXY_KEY` and
  the host file `/etc/minos/watcher/rsk/proxy-key`, mounted read-only at
  `/run/secrets/rsk-proxy-key`. The watcher settings are
  `MINOS_WATCHER_RSK_PROXY_ORIGIN` and `MINOS_WATCHER_RSK_PROXY_KEY_FILE`, both
  or neither.
- Cloudflare places it near `gcp:europe-central2`, which is Warsaw, and reports
  the place in the `cf-placement` header: `local-WAW` when the call also entered
  there, `remote-WAW` when it entered elsewhere. The watcher takes only `WAW`.
  Any other place, or no header, is logged as `rsk_proxy_placement_refused` with
  the place and fails as `connection_failed`.
- When RSK sends no headers for 15 seconds the Worker answers 504. That, 520 to
  527 and 530 are retried like other outages.

Reading a failure while the Worker is configured: `source_refused` means RSK
refused the Worker's Warsaw address; `connection_failed` with the log line above
means Cloudflare ran it elsewhere; `http_status` 403 means the two keys differ,
or RSK answered 403 and the Worker passed it on. In all three cases run the smoke
below. With a key the Worker takes, its `/other` call answers 404, so a 403 on
the role catalog then comes from RSK. If RSK refuses Cloudflare's Warsaw
addresses, it needs another exit in Poland, such as a small Polish server.

Deploy or change the Worker only on the owner's request:

```sh
cd infra/cloudflare/rsk-proxy
npx wrangler@4 secret put PROXY_KEY   # paste the key at the prompt
npx wrangler@4 deploy --route '<worker-host>/*'
```

Smoke it from the production host before the watcher release, with `ssh_host`
from the section above and the key file of the release. Nothing is written on
the host. `<uuid>` is the `uuid` of the active ICD-10 XML in the answer of
`/api/rsk/resource/basic-info/00CD10`:

```sh
origin='https://<worker-host>/api/rsk'
rsk_key() { printf 'header = "x-minos-proxy-key: %s"\n' "$(cat <tmp>/rsk-proxy-key)"; }
ssh_host "curl -sS -o /dev/null -w '%{http_code}\n' '$origin/resource/role/UZYNLG'" </dev/null  # 403
rsk_key | ssh_host "curl -sS -K - -o /dev/null -w '%{http_code}\n' '$origin/other'"             # 404
rsk_key | ssh_host "curl -sS -K - -o /dev/null -D - '$origin/resource/role/UZYNLG'" \
  | grep -iE '^(HTTP|cf-placement|content-type)'
rsk_key | ssh_host "curl -sS -K - -o /dev/null -D - \
  -w 'received %{size_download} in %{time_total} s\n' '$origin/file/get/<uuid>'" \
  | grep -iE '^(HTTP|cf-placement|content-length|received)'
rsk_key | ssh_host "curl -sS -K - '$origin/file/get/<uuid>' | sha256sum"
```

Expect 403, 404, then 200 with `application/json` and a `cf-placement` ending in
`-WAW`, then 200 with the `sizeBytes` of the metadata received. A missing
`cf-placement` stops the release: the watcher would refuse every answer. The
[deployment guide](../validation/validation-deploy.md#rsk-egress-510) has the
release that installs the key.

## Metrics And Alerts

Initial operational signals are:

- API request count by route template and status class;
- warm latency and bounded timeout rate;
- container restart count and health;
- host memory, disk space, and inode headroom;
- operator-run public readiness and known-search failures;
- deployed image digests and dataset release;
- per-source observation age;
- watcher due, running, failed, stale, and disabled status;
- backup age and last restore-test date;
- R2 storage and operation counts against the free tier.

SQLite incidents and `minos watcher status [SOURCE_ID] --json` are the watcher
status authority. Docker's bounded local logs provide process detail. The
self-hosted Uptime Kuma public page provides coarse service state only; issue
#54 remains the future private detailed admin portal. The watcher also
replaces `/var/lib/minos/public/status/sources.json` after every terminal run
and on startup: the allowlisted per-source status `/zrodla` reads (#427). A
failure to write it logs `watcher_status_projection_failed` and changes nothing
else; the next run or restart rewrites it, so a missing or old file is a
display problem, never a watcher state problem. Its `generated_at` and each
watcher's `next_due_at` let a reader tell a stalled watcher from a quiet one. `/zrodla`
treats a watcher more than 2 hours past its earliest `next_due_at` as stalled:
its nodes show "no check since" instead of their last result, and when every
watcher is stalled the page says the source monitor is not reporting (#432).
The edge also serves the file byte for byte at `/api/v1/status/sources`
(`no-store`); an open `/zrodla` tab reads it every 50 seconds while visible and
re-renders its flow section when it changes (#433). Kuma HTTP monitors,
watcher terminal up/down pushes, and notifications do not replace SQLite as the
detailed authority. Monitor requests are best-effort and never block or alter
watcher completion.

The public-edge HTTP monitor checks every 60 seconds and retries 3 times at
20-second intervals before it reports down and notifies (owner setting,
2026-10-16). One failed check, such as the transient Kuma DNS failure of
2026-10-15, no longer pages, and a real outage still alerts after about a
minute. Validation releases avoid the API startup outage (#192); see
[colour activation](../validation/validation-deploy.md#colour-activation-without-downtime-192).

Every monitor notifies the single Telegram destination: the public edge, the
RSK, BAW and NFZ watcher pushes (26-hour window, read from the stopped
2026-10-28 backup) and the data update and activation pushes (43200 seconds,
12 hours, owner-confirmed in the Kuma admin UI on 2026-12-09), all active. The
12-hour window fits a quick run followed by one at the 4-hour cap; see
[processor setup](#data-update-processor-setup). All seven monitors, including
the search probe, are on the public status page, so
`uv run python -m scripts.check_monitoring` (#279) reads them without
credentials, together with public `/readyz`. It also reports a Kuma that
stopped checking, from an edge heartbeat older than 10 minutes, since such a
Kuma sends no alert.

Kuma's uptime percentage for a push monitor is a ratio of beats, not of time.
Each watcher run pushes one beat, so one failed scheduled run plus two failed
retries and one success read as 25% for an outage of 11 minutes (NFZ,
2026-12-14). Read an outage's length from `open_outage` or the run times in
`minos watcher status`, not from the Kuma percentage.

Because Kuma is on the same Mikr.us host, it cannot detect or notify for a total
host, network, or power outage. This limitation is accepted for now. There is no
paid external monitoring SaaS in the accepted design. The check above exits 2
when the status page is unreachable, but only when someone runs it.

Empty log output is not evidence of health until the service, container, and log
filter are confirmed against actually running resources.

## Representative Verification

Before launch, measure on the actual Mikr.us `3.0` host:

- image pull, container startup, and readiness duration;
- total and per-container RSS under concurrent API and watcher work;
- disk use for images, volumes, temporary downloads, and bounded logs;
- reference database open and sentinel-query time;
- exact code, common prefix, no-result, and worst-case bounded search latency;
- JGP group lookup with service-date resolution;
- warm p50, p95, and p99 API latency through Cloudflare Tunnel;
- error rate at expected launch concurrency and a documented burst;
- watcher memory and disk use while streaming a representative large file;
- backup and full empty-host restore duration;
- mobile and desktop startup and end-to-end search latency.

Record launch SLOs and resource budgets before judging results. A low-traffic
quiet window is not representative verification.

## Security Operations

- Patch the Mikr.us host and Docker on a documented cadence and after relevant
  security advisories.
- Rotate credentials exposed in source, logs, terminal output, or another
  project's setup before reuse.
- Restrict the GHCR token to package read access and the required package.
- Do not mount the Docker socket into Watchtower or application containers.
- Keep the registry, source bucket, recovery images, and control database
  private.
- Review R2 lock, lifecycle and token-scope changes before applying them.
- Scan images and exercise the actual runtime after formatter or autofix passes.
- Report vulnerabilities through GitHub private vulnerability reporting.

## Data Refresh Operations

Current validation scope, 2026-10-06: unattended processing/activation is parked
in #141. Continue the reviewed operator update process and existing validation
deployment playbook; do not enable automation or change live trust/credentials.
The numbered pipeline below describes the deferred target, not current operations.

Owner-approved policy, 2026-10-05: supported routine data-only changes activate
automatically after all reviewed gates pass. Capture alone is not promotion.
The #21 pipeline is still unimplemented; current validation deployments remain
explicit operator actions until that separately tested boundary is delivered.

1. The watcher detects a source change and archives exact raw bytes to R2.
2. It commits the observation, artifact references, source cursor, and bounded
   change or incident record to the control database.
3. #21 automatically selects an exact recovery image and change record. Its
   protected processing workflow uses a read-only archive credential to
   verify key, checksum, revision and observation identity, then emits
   a pinned manifest proposal with provenance and a logical diff. The watcher
   receives no GitHub token. Manual dispatch is a recovery path, not a routine gate.
4. Apply the reviewed significance policy to source terms, structure, dates,
   ruleset pairing, unresolved references, logical changes and runtime behavior.
   Routine candidates proceed; failed or significant candidates require review.
5. Build and verify a complete immutable reference database and compatible images.
6. Automatically promote the exact tested candidate through the signed release
   contract, verify actual public behavior and record durable activation. Roll
   back the complete set on failed post-activation checks, never individual rows.

Large or unexplained source diffs block release. A new base act requires manual
review beyond automated comparison.

### New Base Act And Conditions Review Checklist

A new base act is not a routine amendment even when its workbook parses:

1. Pin the act, consolidation/amendment lineage and exact attachment bytes.
   Independently record publication, entry into force, service applicability and
   knowledge evidence; never derive them from a filename or download date.
2. Verify workbook layout, sheets, merged-cell structure, column meanings,
   source consumption and parser/transformation identity. A new layout needs a
   reviewed parser change, not wider automatic acceptance bounds.
3. Review old/new group/product codes and catalog context (1a versus 1ae),
   renumbered legal clauses, directional list labels and source-local vocabulary.
   Do not equate internal row/list/selector IDs across releases or infer renamed
   groups from similar titles. Record explicit correspondence or unpaired changes.
4. Compare condition trees, Boolean operators, selectors, thresholds, ranks,
   age/LOS boundaries, discharge modes, exclusions and guarded source fragments.
   Retain unsupported conditions and their reasons; they must not disappear or
   become executable defaults during a renumbering or structural rewrite.
5. Recheck source-local list membership including duplicates and markers, then
   recompute exact dictionary correspondence against explicit ICD release pins.
   Missing dictionary matches stay visible, not deleted or replaced by parents.
6. Review catalog/conditions/algorithm/dictionary pairing, MODTAR binding state,
   supersession, gaps, retroactivity and row-level deferred applicability. Exercise
   both sides of every changed boundary plus knowledge dates before/after publication.
7. Inspect the complete logical diff and separate substantive changes from source
   row/order/provenance movement. Run build/open integrity and actual CLI checks;
   record exact old/new identities, reviewer and dispositions for unexplained changes.
8. Approve a new supported policy/profile only after representative runtime and
   rollback evidence. Stop #21 promotion and notify the owner until these checks
   are reviewed; a readable diff is evidence, not automatic legal clearance.

### Failed Data Updates And Telegram

Record a durable incident and notification intent before attempting delivery.
Send each failed candidate to the existing Kuma Telegram destination with its
source/change/candidate identity, failing stage, stable failure code, bounded
allowlisted expected/observed checks, active retained/rollback release and a
private receipt or workflow link. Details must come from typed safe diagnostics,
not raw exception strings or source rows. No queries, encounter data, credentials,
signed URLs, headers, cookies, local paths or stack traces enter Telegram.

Use a distinct data-update event/target, not a watcher heartbeat that could
misreport a successful capture. Generic watcher `failed` pushes are insufficient.
Each distinct failed candidate must notify even if the monitor is already down;
bounded retries deduplicate one failure, not all subsequent failures. Keep
delivery intent pending on send failure and expose its separate incident for
operator retry. A send failure cannot mark processing successful, undo a valid
activation, advance the activation cursor or erase the original failure.
Verify actual private delivery and redaction before enabling #21 automation.

### Data-Update Processor Setup

The [host processor](archive-processing.md#host-processor-141-phase-b3) runs in
the reference API image, so it starts working after the API release that ships
`minos processor run`. Owner steps:

1. Create a Cloudflare R2 API token with Object Read & Write on
   `minos-archive`: the processor reads inputs and appends phase C receipts,
   and the bucket lock, not the token, refuses overwrite and delete.
   It lives in the MinosHealth vault as the login item
   `minos-production-processor-r2-credentials` (ID
   `3lapt4pwp43x2rojdjzccsumhi`; its title starts with a space, so use the ID)
   with the fields `access key id` (32 hex) and `secret access key` (64 hex).
2. In Kuma, create two push monitors with a heartbeat interval of 43200
   seconds (a quick run then a capped one: six-hour timer, jitter, the
   4-hour run cap and activation), **Retries 0** (a pending
   push does not notify) and the Telegram notification: `data-update` for
   verdicts and `data-activation` for activation outcomes (#141 phase C).
   Their push tokens (the 32 characters after `/api/push/`) are the
   `data_update` and `data_activation` fields of the `MinosHealth Uptime Kuma`
   item (ID `clb4foeld7unl27zh7o6ainxja`), beside the watcher tokens. Both
   fields must exist before the install below, which reads them.
3. After the API release, install the processor. The subshell builds the
   credential file and the Kuma target in a private temporary directory and
   removes it on exit:

   ```sh
   (
     set -euo pipefail
     umask 077
     secrets="$(mktemp -d)"
     trap 'rm -rf -- "$secrets"' EXIT INT TERM HUP
     printf '[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n' \
       "$(op read 'op://MinosHealth/3lapt4pwp43x2rojdjzccsumhi/access key id')" \
       "$(op read 'op://MinosHealth/3lapt4pwp43x2rojdjzccsumhi/secret access key')" \
       > "$secrets/r2"
     printf '{"version":1,"sources":{"data-update":"%s","data-activation":"%s"}}\n' \
       "$(op read 'op://MinosHealth/clb4foeld7unl27zh7o6ainxja/data_update')" \
       "$(op read 'op://MinosHealth/clb4foeld7unl27zh7o6ainxja/data_activation')" \
       > "$secrets/kuma.json"
     ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
       uvx --python 3.14 --from ansible-core==2.21.4 ansible-playbook \
       infra/ansible/processor.yml \
       -e processor_r2_credentials_source="$secrets/r2" \
       -e processor_uptime_kuma_targets_source="$secrets/kuma.json"
   )
   ```

4. Start one run and read its two journal lines:
   `systemctl start minos-processor.service` and
   `journalctl -u minos-processor.service -n 5 --no-pager`. Expect
   `{"processor_host": "completed"}` and a verdict line, or `failed: fetch` if
   a live input is missing from R2. This first run also confirms the
   `minos_monitoring` network name, the runner-created
   `minos-processor-egress` bridge under the host firewall and the host build
   time. After a failure, `docker logs minos-processor` shows the run.

Later applies may omit both sources; the installed files are kept and
re-checked. `processor.yml` never touches the `minos` Compose project.

Automatic activation (#141 phase C) is off until the owner lists classes:

```sh
ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
  uvx --python 3.14 --from ansible-core==2.21.4 ansible-playbook infra/ansible/processor.yml \
  -e '{"processor_activation_classes": ["icd10-pl", "icd9-pl"]}'
```

The third class is `jgp-statistics` (#365). Its rollout has five host steps, in this
order; the owner approves the exact commands of each:

1. Apply `processor.yml` with the class list as it is now. The new runner works with the
   API image that is live, so it goes first; the old one refuses the request of a
   monthly report.
2. Release the API and the edge with `deploy_validation`. From here the processor judges
   captured reports, but none is captured yet.
3. Deploy the `minos-dane-gov` Worker and smoke it from the host
   ([Polish Egress](#polish-egress-for-danegovpl-349)): the October 2026 report has to
   arrive with 200, an allowlisted `x-minos-colo`, no `content-encoding` and
   57,365,255 bytes. Stop here if it does not. Record its download time.
4. Release the watcher with `deploy_watcher`. After its next NFZ runs the captured
   October report has the SHA-256 that `manifests/sources/jgp-statistics.json` pins.
   This step is forward only, for the watcher and for the API and edge.
5. Wait for the first new report to be judged in shadow: `data-update` shows
   `would_activate jgp-statistics-...`, then `manual statistics <month>` once, and
   `data-activation` shows `disabled jgp-statistics-...`. Read its ratios and lost
   searches in the journal line, then apply `processor.yml` with `jgp-statistics` added
   to the list. The next run activates the waiting bundle.

`[]` turns it off again. Each apply rewrites the allowlist, so pass the list
on every apply. `data-update` down with `manual jgp <document id>` means BAW
published a JGP catalog or characteristics workbook that no live release
serves: build and deploy the reviewed release as before; the next run after
it serves those workbooks brings the monitor up. `manual icd11 <version>` is
the same for a new RSK `99ICD1` ICD-11 PL export or map workbook: download
the files, add them to the manifest and the archive, upload them to R2
create-once with the operator key and release a reviewed bundle.
A new NFZ monthly JGP report (#283) that the processor refused, or that waits
while its class is not listed, can ship as reference data: pin the raw
report in `manifests/sources/jgp-statistics.json` from the `dane.gov.pl` API
(resource ID, publication date, SHA-256, size, reviewed row counts; the publication
date cannot lie after the capture), put it in `data/archive`, run
`uv run python -m scripts.extract_jgp_statistics`, copy
the raw report and its extract to R2 create-once with the operator key, and
release a reviewed bundle; without the extract in R2 the processor reports
`failed: fetch`. `minos data candidate-jgp-statistics` checks the archived raw
report against a copy of the live bundle first (#365;
[the two case files it needs](archive-processing.md#shadow-monthly-jgp-report-365-c1)):
exit 0 prints the finished pin, row counts and extract included, and leaves the
extract in the archive. Add the printed `pin` to `reports` in
`manifests/sources/jgp-statistics.json` (without the report that
`removed_month` names, if any) and set `release_id` to the printed one; `scripts.extract_jgp_statistics`
then repeats the extract and copies the pins into the validation dataset, and the
two uploads and the release remain;
`lost_searches` lists up to two reviewed names the new figures would push out of
the top five. Exit 9 names the
limit it broke; read the report before pinning it by hand.
`manual eli <dictionary>` means the Dziennik Ustaw act behind the ward
specialty or discharge-mode dictionary has a new amendment, consolidated text
or status (#282; `/zrodla` lists the findings): check the annex, then either
re-pin the dictionary or add the reviewed amendment to
`src/minos/ingest/watchers/eli/client.py`, and deploy the watcher; its next
run clears the alert. When `data-activation` reports
`activation failed: retries_exhausted`, the accepted bundle stays in
`/var/lib/minos/processor/accepted/` for inspection, and the last good release
keeps serving. To try again, delete `activation/attempts.json`; to give up on
that candidate, delete the accepted directory and its `request.json`. An
activated release is rolled back like any other, with its stage key:
`uv run python -m scripts.deploy_validation rollback --revision data-<database SHA-256>`.
After an activation, add the release to the repository manifest before the
next reviewed release: `plan` refuses a bundle that drops a live release.

For a monthly JGP report (#365) a script does that:

```sh
uv run python -m scripts.copy_live_statistics --archive-root data/archive
```

Run it in the main checkout, which holds the host variables and the archive. It
reads the live pins through the read-only `inspect`, downloads a raw report the
archive lacks from its pinned `dane.gov.pl` address, checks its SHA-256, repeats the
extract and requires it to equal the live one. It writes local archive files and
the two manifests that hold the pins, nothing else, and needs no R2 key: an
activated report has both files there already. A pinned month newer than the live
ones stays. On any difference it stops with the month and changes no manifest:

- `dane.gov.pl now serves another file for <month>`, or an answer other than 200:
  NFZ has replaced or removed that file. Copy the raw report from R2 into the
  archive's `blobs/sha256/` under its SHA-256 and run the script again.
- `the extract for <month> differs from the live one`: this checkout's parser is not
  the one that made the live extract. Find out why before a release.
- `the repository pins a later file than the live one for <month>`: a reviewed
  replacement is waiting. Release it with `--replace-month`, or remove that pin.
  If the live bundle also holds a month the repository lacks, `--replace-month`
  alone cannot work, because `plan` refuses the missing month: remove that pin, run
  the script, pin the replacement again, then release with `--replace-month`.

Then review the diff, build the bundle and run `plan`.

`manual ranks <release>` means a live CZS ICD-9 release, in force today or
starting later, has no reviewed rank list (#410): an activated generation
never gets one by itself, so its code pages show "Nie wybrano wykazu rang" and
`plan` refuses the next bundle once it is in force. Check that the rank list
applies to that release (the version NFZ recognises for settlement in the rank
list's year, every ranked SZP code present), add the release to the
komunikat's `additional_icd9_release_ids` in the reviewed manifest, with the
live release itself if it is not there yet, and release a rebuilt bundle. A
release the list does not apply to needs the next year's rank list instead.
The monitor stays down until a live bundle binds it.

Monthly JGP reports (#365) have three messages. Each is sent once per report; the next
run goes back up with `pending statistics <month>`, because a monitor held down would
hide a real failure for days. A failure during that one window, about six hours, sends no
second alert. Kuma only notifies on a change, so a report arriving while the monitor is
already down sends none either; the heartbeat history in Kuma's signed-in UI still shows
the pending message. `check_monitoring` does not report it, because the public status page
omits push messages (#457); on the host, the processor's summary line lists each waiting
report under `statistics` (`journalctl -u minos-processor.service`).

- `rejected jgp-statistics <month> <criterion>/<code>` names the limit or rule the report
  broke ([list](archive-processing.md#shadow-monthly-jgp-report-365-c1)). It is judged
  again only when its file, the live bundle, the policy or the processor's rules
  change. Read the report, then release it by hand as above or leave it.
- `failed statistics <month> <step>` means a judgment ended without a verdict: `killed`,
  `build`, `acceptance` or `extract` (the upload to R2). The next run tries once more,
  then stops with `build/judgment_not_finished`. `fetch` means a file is missing in R2 and
  is tried on every run. To allow two more attempts after the cause is gone, delete
  `/var/lib/minos/processor/state/statistics-state.json`; every alert is then sent
  again once.
- `manual statistics <month>` means the report is not live and the processor will not
  change that by itself: it was accepted but `jgp-statistics` is not listed or the
  activation failed, the watcher has not captured it, or an earlier month or an accepted
  ICD release waits first.

It clears on the next run after a live bundle holds the report. When a reviewed release
replaces a month that is already live, `plan` refuses it as other bytes until the release
names it: add `--replace-month <month>` to `plan` or `deploy`.

`manual size <used> of 1024 MiB`, `manual sources <used> of 16` and
`manual catalogs <used> of 8` mean the live bundle is close to a limit (#497):
its database takes 70% of the size limit or more, or the next ICD-9 update or
JGP act would not fit the manifest. Updates still work; at the limit itself every
new candidate fails to build. Each limit alerts once, then stays visible as
`pending ...` with the monitor up (`pending_capacity` in the processor's summary
line), and like the messages above it sends no second alert if the monitor was
already down. It clears on the first run after a live bundle leaves room. Raising a limit or dropping a release is an owner
decision: each loaded release also takes API memory.

`rejected <system> history/live_release_rows_changed` or
`history/non_terminology_rows_changed` means the candidate would change, drop or
add a row in something the live bundle already serves. Nothing is activated.
The usual cause to rule out first is an image whose importers changed since the
live bundle was built: release a bundle built from that image after comparing the
two, and the next run judges the update against it.

`rejected <system> history/bundle_layout_changed` comes from the same check: the
candidate has another set of tables, columns or keys than the live bundle, so the
rows cannot be compared. Nothing is activated. The image builds a different bundle
format than the live one: release a bundle built from that image, and the next run
judges the update against it.

`rejected <system> history/shared_column_not_compared` means both bundles have a
column in a shared terminology table that the check does not read yet. Nothing is
activated, and a new bundle alone does not clear it: the check in
`candidate_history.py` has to cover the column first.

## Mutable Product Data Gate

The watcher control database is operational metadata, not product or user data.
If accounts, favourites, annotations, analytics, subscriptions, or other user
writes are added, work stops until their separate design includes data
classification, retention, access control, encrypted off-site backups, and a
tested recovery procedure. Encounter payloads remain prohibited from storage.
