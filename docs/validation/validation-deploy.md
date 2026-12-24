# Validation Deployment Updates

Status: updates run through `scripts/deploy_validation.py` (#109), described in
[Automated Updates](#automated-updates). The manual procedure below is what the
tool automates, and it stays the reference and fallback; it was last performed by
hand on 2026-10-02 for `b599f3e` (#106). This is the temporary public-data
validation path from [reference-web-rollout.md](reference-web-rollout.md), not
the signed product release of #41 or the full Compose deployment of #27.

## Scope

An update replaces exactly three identities on the Mikr.us host:

- the reference API image digest, which also moves the API to the other colour
  (`reference-api-blue` or `reference-api-green`, see
  [Colour Activation](#colour-activation-without-downtime-192));
- the `edge` image digest;
- the read-only reference bundle, selected by its database SHA-256.

Everything else stays as it is: `watcher`, `cloudflared`, `uptime-kuma`, their
volumes, secrets, schedules and control state. Watcher and `cloudflared` images
change only through their own bounded releases (`deploy_watcher`, and
`deploy_tunnel` in [Tunnel Updates](#tunnel-updates-270)). No watcher database is restored
and the maintenance-only Ansible playbook is never run over an active
validation deployment.

`scripts/render_validation_compose.py` covers only the first cutover from the
maintenance edge: it refuses a base that already contains `reference-api`.
Every later update edits the live Compose file instead, swapping the three
identities and the API startup grace period described below.

The update path migrates the known legacy `reference-api` healthcheck
`start_period` from `20s` to `120s`, matching the first-install renderer and
the measured full-conditions startup. An existing `120s` stays unchanged;
an unknown startup policy is refused rather than overwritten. Probe command,
interval, timeout and retries are preserved. Rollback restores the exact prior
Compose, including its prior startup policy. On 2026-10-04 the first #32/#130
cutover rolled back because the old update path had retained `20s` despite a
116-second isolated startup measurement. This migration fixes that path.

## Inputs

| Input | Source | Check |
| --- | --- | --- |
| Source revision | reviewed `main` commit | `git ls-remote origin refs/heads/main` |
| API and edge digests | manual `reference-validation.yml` dispatch on that commit | job verifies `linux/amd64` and the `org.opencontainers.image.revision` label |
| Reference bundle | `minos data build` from a reviewed source manifest and the private archive | database SHA-256 in the bundle manifest; deterministic rebuild |
| Previous identities | live `/opt/minos/compose.yaml` on the host | must equal the last activation record |

The publish job uploads `validation-release.json` as the `validation-release`
run artifact (revision, run ID and attempt, both exact `@sha256:` references,
90-day retention). Before #109 the digests were only in the step summary and
were copied from job logs.

The bundle build reads every pinned blob from the archive root. A blob that is
missing locally (on 2026-10-02 the three komunikat files existed only in the
private watcher archive) may be restored from the official upstream URL in the
reviewed manifest, but only if its byte size and SHA-256 match the manifest
exactly. Any mismatch stops the update; never re-pin a manifest to make a
build pass.

## Host Layout

All paths are under `/opt/minos`, root-owned except `usage/`.

| Path | Content | Mode |
| --- | --- | --- |
| `compose.yaml` | live Compose project `minos`, JSON | `0600` |
| `reference/<database-sha256>/` | `manifest.json`, `minos.db`, `review.txt` | dir `0755`, files `0444` |
| `validation-stage/<revision>/` | `bundle.tar.gz`, `deployment.json`, `compose.json`, `image-pull.log`, `ob`, `oa`, `compose-operations.log`, `activated-at.txt`, optional `activation-receipt.json` | dir `0700` |
| `validation-rollback/<revision>/compose.yaml` | the live Compose file captured before that revision was activated | `0600` |
| `usage/` | daily MCP usage counts (#463), created by activation, which also resets its owner (UID 10004) and mode every time; mounted read-write into the API; never pruned | dir `0700` |
| `.validation-deploy.lock` | exclusive lock held by every mutating tool command | `0600` |

`deployment.json` uses the `Deployment` model of
`scripts/render_validation_compose.py`: `api_image`, `edge_image`,
`source_revision` and `database_sha256`.

Before #109 nothing pruned these paths. Measured on 2026-10-02 after five
validation revisions: three bundles of 62 to 130 MiB, stage directories of up to 74 MiB,
and 2.9 GB of images of which 1.4 GB were reclaimable, with 19 GB of the 25 GB
disk free. Each update now adds about 520 MB of images, one bundle and one staged
archive.

## Manual Update Procedure

Run from the repository root with the materialized inventory described in
`infra/ansible/README.md`. Each step stops on the first failure.

1. **Preflight.** Confirm that remote `main` is the reviewed revision and that
   the publish run for that revision succeeded. Read the host state without
   changing it: service health, available memory (at least 300 MiB), free
   disk, and the current `reference-api` and `edge` images and bundle path.
2. **Build the bundle** locally into a new directory and record its database
   SHA-256. Open it with `open_reference_bundle(..., full_conditions_check=True)`,
   which ignores the build's conditions receipt (#477; `plan` does the same), and
   query one known exact code for every newly exposed feature.
3. **Upload.** Create `validation-stage/<revision>` (it must not exist), copy a
   deterministic `tar --owner=0 --group=0 --sort=name` archive of the three
   bundle files, and compare the archive SHA-256 on both sides.
4. **Install the bundle** into a temporary sibling directory, verify the
   database SHA-256, set ownership and modes, then rename it to
   `reference/<database-sha256>`. The final path must not exist beforehand.
5. **Record** `deployment.json` and copy the live `compose.yaml` to
   `validation-rollback/<revision>/compose.yaml`.
6. **Render** `validation-stage/<revision>/compose.json` by loading the live
   file and asserting the expected previous API image, edge image,
   `MINOS_REFERENCE_DATABASE_SHA256` and the single read-only `/app/data`
   bind source before replacing those four values and migrating the known API
   startup grace to 120 seconds. The API moves to the other colour, and the
   edge moves to that colour's network and dependency. Any other starting
   state or network topology is refused.
7. **Pull** both digests into `image-pull.log`.
8. **Activate.** Require `MemAvailable` of at least 300 MiB plus the API
   memory limit, record the operational container IDs and restart counts
   (`ob`), install `compose.json` as `compose.yaml`, then use the host helper's
   bounded readiness transition. It starts each service separately and retires
   the superseded colour last:

   ```sh
   docker compose --project-name minos --file /opt/minos/compose.yaml \
      up --detach --no-deps reference-api-blue
   # The helper requires real API health before starting edge, then waits for
   # `search_warm` on the new API's own /readyz (#332).
   docker compose --project-name minos --file /opt/minos/compose.yaml \
     up --detach --no-deps edge
   # Only after real edge health: stop and remove the previous colour.
   docker stop --time 10 <previous API container ID>
   docker rm <previous API container ID>
   ```

   Never restart `minos-compose.service`: its start path stops the watcher.
   Both starts and all inspections share one 300-second deadline. Initial
   unhealthy status may recover; exits, OOMs, new restarts, ambiguous state or
   lost API readiness fail the transition. Between the two starts the helper
   polls the new API's `/readyz` with `docker exec` for `search_warm` for up to
   90 seconds, stopping about 60 seconds before the deadline, and records the
   outcome as `search_warm` in `compose-operations.log` and in the `activated`
   answer: `warm`, `not_warm` at the bound, `unknown` after three failed probes,
   `unsupported` for an API before #332, `no_time` when startup left no room, or
   `skipped` without overlap, when the old API is already gone, and on rollback,
   which restores service first. None of them fails the transition: a cold API
   is slower, not broken. If activation fails, reinstall the
   rollback file and attempt the same transition once with a new deadline.
9. **Confirm isolation.** Record `oa` and require it to equal `ob`: watcher,
   tunnel and Kuma keep the same container IDs and restart counts.
10. **Verify publicly** through `https://minoshealth.pl`, remembering that
    Cloudflare caches `/slowniki/` pages for up to an hour, so a page can show
    the previous release: `/readyz` is ready;
    one exact request for each newly exposed API route returns the expected
    evidence; one code page renders it; then run the browser review at desktop
    and mobile width (see the public-target note in
    `reference-web-rollout.md`) and look at the screenshots. Do not run load or
    stress tests on the host.
11. **Receipt.** Record revision, digests, database SHA-256, readiness dataset
    identity, activation time, previous revision and rollback path, available
    memory, the isolation result, the checks run and their scope. Add the same
    facts to the delivering issue.

### Rollback

Rollback restores `validation-rollback/<revision>/compose.yaml` as
`compose.yaml` and repeats the step 8 bounded readiness transition. The previous
colour is a different service, so it starts beside the current one; if it is
still running (a failed activation) Compose reuses it unchanged. Without room
for two APIs, rollback retires the current API first and accepts downtime rather
than refusing recovery. The previous bundle and
images remain installed, so rollback needs no network access. Bundles must not
be deleted while any retained rollback file references them.

## Lessons From 2026-10-02

- Identities were copied by hand from a job log, the live host and a local
  build into a one-off script. A typo would only have been caught by the
  previous-identity assertions.
- The publish job exposes digests only in human-readable output.
- The local archive lacked pinned blobs that the private watcher archive held.
- The rank browser script always mapped the hostname to loopback; #108 limits
  that to `http:` targets so the same script reviews the public site.
- The agent harness gates production reads, uploads and deploys separately, so
  an agent-run update needed three owner approvals. A single checked-in
  command can be allowed once by an exact rule instead.

## Automated Updates

`scripts/deploy_validation.py` runs the manual procedure with the same
assertions. Local steps resolve identities; host steps stream the stdlib-only
`scripts/validation_host.py` to the host's Python 3.12 over the SSH options of
`infra/ansible/ansible.cfg` (pinned ED25519 host key, key-only, batch mode).
Parameters travel base64-encoded and are validated on both sides; nothing is
interpolated into a remote shell. CI never receives SSH access, host secrets or
the Docker socket.

### Release

1. Merge the reviewed change to `main`.
2. Wait for the full CI run that the push to `main` starts (#272); it checks
   the merged PRs combined, including any merged while behind `main`, and is
   never cancelled. Dispatch `reference-validation.yml` on `main`, which
   publishes the images, and wait for both to succeed:

   ```sh
   gh workflow run reference-validation.yml --ref main
   gh run list --branch main --limit 2
   ```

3. Build the bundle from the reviewed manifest (see Inputs for missing blobs):

   ```sh
   uv run python -m minos data build \
     --manifest manifests/sources/reference-conditions-public-validation.json \
     --archive-root data/archive --output data/bundles/bundle-<revision>
   ```

   A new bundle also passes the search budget. Exit 1 names any broad term past
   95% of the 2,000,000 operations a search may use:

   ```sh
   uv run python -m scripts.check_search_budget data/bundles/bundle-<revision>
   ```

4. Deploy:

   ```sh
   uv run python -m scripts.deploy_validation deploy \
     --revision <main sha> --run-id <publish run id> \
     --bundle /path/to/new/bundle --chromium /usr/bin/chromium
   ```

   Then look at the screenshots in
   `test-output/validation-deploy/<revision>/browser/`.

`verify` also refuses a public homepage containing `/cdn-cgi/`: a proxy
rewrite such as Cloudflare email obfuscation changes served HTML and injects a
script (see [the site audit](site-audit.md)).

`deploy` runs `plan`, `stage`, `activate`, `verify` and, unless `--no-prune`,
`prune --keep 1 --apply`. It stops at the first failure with one JSON `failed`
event; every step can be rerun on its own with `--revision <sha>`. Every event
of a run is also appended in full to
`test-output/validation-deploy/events/<UTC time>-<command>.jsonl`; a `pruned`
event longer than 2,000 characters prints its scalar fields with the log path
and the names of the omitted fields (#272). Every other event, such as
`inspected`, `planned` or a receipt, prints in full. Run the command
without `| tail` or `grep`, so the approved command and its output stay
complete. `plan` estimates `free_bytes_after_release`: free disk minus 520 MB of
images and, unless the bundle is already live, the bundle files, before any
cleanup. Below the data processor's 4 GiB minimum (`MIN_FREE_BYTES` in
`scripts/processor_host.py`) it also prints a `disk_warning` event; run `prune`
first, or the automatic data updates stop until the disk is cleaned.
`available_mib` in these events is the host's available memory
(`MemAvailable`), not disk; free disk is `free_bytes` in `inspected`.

### Release To Schema 14 (#497)

The production manifest builds schema 14 since #497's sixth step. The release
moves the image and the bundle together: an image from before the change refuses a
schema 14 bundle, the new image serves both formats. Merging changes nothing on the
host. The processor copies the manifest of the bundle that is live, so it keeps
judging and building schema 13 until this release, and the API image carries only
`manifests/policy`.

Every step on the host needs the owner's word. Values in `<...>` come from the
command that prints them, never from memory. The rehearsal behind the figures is in
[archive-processing.md](../v0.0.1/archive-processing.md#schema-14-release-rehearsal-497).

1. **Images.** After the merge, with `main`'s CI green for `<main sha>`:

   ```sh
   git ls-remote origin refs/heads/main
   gh workflow run reference-validation.yml --ref main
   gh run list --workflow reference-validation.yml --branch main --limit 1
   ```

2. **Bundle.** Build it, compare it with the live one and check the search budget.
   The comparison must end without a difference:

   ```sh
   uv run python -m minos data build \
     --manifest manifests/sources/reference-conditions-public-validation.json \
     --archive-root data/archive --output data/bundles/bundle-<main sha>
   uv run python -m scripts.compare_reference_bundles \
     data/bundles/<live bundle> data/bundles/bundle-<main sha>
   uv run python -m scripts.check_search_budget data/bundles/bundle-<main sha>
   ```

3. **The host copy of the cleanup**, before the release. The processor runs the
   installed `/opt/minos/bin/validation_host.py`, and the copy from before #497
   deletes the schema 13 bundle and images after the first data update. Pass the
   activation classes that are live, because each apply rewrites the list.

   The playbook installs both scripts from the local checkout as programs that root
   runs, so run it from a clean checkout of `<main sha>`. `git status` must print
   nothing:

   ```sh
   git switch --detach <main sha>
   git status --porcelain
   ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
     uvx --python 3.14 --from ansible-core==2.21.4 ansible-playbook \
     infra/ansible/processor.yml \
     -e '{"processor_activation_classes": ["icd10-pl", "icd9-pl"]}'
   ```

   Then compare what is installed with that commit. Both pairs must match:

   ```sh
   git show <main sha>:scripts/processor_host.py | sha256sum
   git show <main sha>:scripts/validation_host.py | sha256sum
   ANSIBLE_CONFIG=infra/ansible/ansible.cfg \
     uvx --python 3.14 --from ansible-core==2.21.4 ansible minos-production \
     -m ansible.builtin.command \
     -a "sha256sum /opt/minos/bin/processor_host.py /opt/minos/bin/validation_host.py"
   ```

   The dry runs of `prune` below cannot show this: they send the workstation's copy.

4. **Before.** Note `live_revision` (`<old sha>`), `live_stage`, `available_mib` and
   `free_bytes`. Start outside a processor run: both take the deployment lock. Runs
   start at 01:30, 07:30, 13:30 and 19:30 host time and last up to 4 hours when there
   is something to judge.

   From the same checkout, `prune` without `--apply` tries the new cleanup on the
   host's real records and deletes nothing. It now reads further back than before, and
   stops with `live release matches several staged revisions` if two old stages name the
   same images and bundle. If it fails, do not release: the same cleanup would fail after
   the release and after every data update.

   ```sh
   uv run python -m scripts.deploy_validation inspect
   uv run python -m scripts.deploy_validation prune
   uv run python -m scripts.measure_api_load public --output test-output/before-schema-14.json
   ```

5. **Release.** `deploy` stops at the first failure; a failed activation restores the
   old pair by itself.

   ```sh
   uv run python -m scripts.deploy_validation deploy \
     --revision <main sha> --run-id <publish run id> \
     --bundle data/bundles/bundle-<main sha> --chromium /usr/bin/chromium
   ```

   Take the transition time and `search_warm` from its output, and `api_startup` and
   `search_warmup` from the API's log.
6. **After.** Measure again, at once and, into a second file, after the next processor
   run:

   ```sh
   uv run python -m scripts.deploy_validation inspect
   uv run python -m scripts.measure_api_load public --output test-output/after-schema-14.json
   uv run python -m scripts.deploy_validation prune
   ```

   The dry run must list neither the schema 13 bundle nor its images.
   `journalctl -u minos-processor.service -n 5 --no-pager` shows the run. With
   nothing new to judge it ends in under a minute, and the `data-update` monitor
   drops the size warning. The first build on the host comes with the next publisher
   release: `docker logs minos-processor` then has the seconds of each stage.
7. **Until the release is accepted**, release nothing else:

   - No watcher, tunnel or Kuma image. Each changes the live Compose, and the rollback
     below then refuses.
   - No second reference release, not even a small fix. `deploy` ends with
     `prune --keep 1 --apply`, which keeps one code release back. That is then the first
     schema 14 release, and the schema 13 bundle and images are deleted.

   If a fix cannot wait, `--no-prune` alone is not enough: the processor runs the same
   cleanup after each data update it activates. In this order, each with the owner's
   word:

   1. Turn activation off: step 3 with `"processor_activation_classes": []`. Updates are
      still judged, none goes live.
   2. Run step 5 for the fix with `--no-prune`. It needs about 690 MiB more disk.
   3. Run `prune --keep 2`. The dry run must list neither the schema 13 bundle nor its
      images. If disk is short, `prune --keep 2 --apply` frees the rest and keeps both
      steps back.
   4. Turn activation on again only after acceptance.

**If the release waits after step 3**, data updates still go live on schema 13, and the
new cleanup keeps each of their bundles. An ICD-10 update there takes 962 MiB, against
170 on schema 14. Schema 13 has room under its 1 GiB bound for one ICD-10 release, or by
the estimates in #497 for two or three ICD-9 releases, so the wait costs at most about
3 GiB. The last recorded free disk is 11.0 GiB (2026-12-22, after the cleanup of #498).
That leaves about 8 GiB, enough for the release (690 MiB) above the processor's 4 GiB
floor. Read `free_bytes` again before the release: below 5 GiB, free disk first.

| Measured | Expected | Roll back when |
| --- | --- | --- |
| Activation | under the 160 s of release `9d34f58`, the last recorded here | it fails and does not restore the old pair by itself |
| `verify` and any answer | same answers as before | a grouping differs from the old release, or a page or search is wrong |
| Correctness under `measure_api_load` | no 5xx except closed deadline answers | an edge 5xx, an API 500 or an `unavailable` 503 that a second run repeats |
| p95, one user and four | at or below the run before | over the objectives in [api-load.md](api-load.md#objectives) while the run before met them, in two runs |
| Gruper `busy` at four users | often over 5%, before and after: two cases a second are admitted | not a reason |
| API memory | process memory below 400 MiB (at most 366 in the rehearsal), no OOM kill | an OOM kill or a restart |
| Free disk | falls by about 690 MiB before the cleanup: 520 of images, 170 of bundle | not a reason: keep 4 GiB free |
| First judged update | about 75 minutes, estimated from the November ratio; cap 4 hours | a live answer changed. A refused or failed run changes nothing live: turn activation off with `[]` and investigate |

**Rollback.** It uses only what is on the host, no registry and no upload:

```sh
uv run python -m scripts.deploy_validation inspect
uv run python -m scripts.deploy_validation rollback --revision <live_stage>
```

`<live_stage>` is `<main sha>` right after the release. After a data update it is
`data-<database SHA-256>`, and one rollback goes back one step. Repeat both commands
until `live_revision` is `<old sha>`. `rollback --revision <main sha>` is refused while a
data update is live.

After a rollback:

- The old processor image reads the state file as it is. A verdict names the live
  database, so it judges the same publisher files again on schema 13, and activates
  them there if their class is on. That is a full judgment at the old cost, by
  estimate 2 to 2.5 hours for one release. One run judges both dictionaries, so with
  an ICD-10 and an ICD-9 release waiting it takes about 3.7 hours of the 4 allowed, and
  a run past the cap ends without a verdict. A schema 13 bundle has room for one of the
  two; the other is refused with `candidate_build_failed`. To keep an accepted one from going live, turn activation off first.
- The schema 14 bundles and images stay until the next cleanup, which the next data
  update runs.
- The same revision cannot be staged again on a host that has moved on, because its
  staged Compose is written once. A second attempt needs a new commit on `main`, whose
  manifest names every release activated meanwhile (`plan` refuses it otherwise).

### Commands

| Command | Checks and effect | Host change |
| --- | --- | --- |
| `inspect` | live identities, live revision, Compose SHA-256, memory, disk, container health | none |
| `plan` | revision is remote `main`; publish run is a successful `workflow_dispatch` of that commit on `main`; artifact matches; bundle opens and its database matches its manifest; for rank bundles samples a ranked code of the ICD-9 release in force that Polish day, the release its page shows, and refuses a bundle whose release in force has no rank list (#408); records the live Compose SHA-256; warns when the release would leave less free disk than the data processor needs (#498); writes `test-output/validation-deploy/<revision>/plan.json` | none |
| `stage` | live Compose unchanged since `plan`; deterministic archive upload (skipped if the bundle is installed); checksum; atomic install as root `0755`/`0444`; `deployment.json`; rollback copy; identity swap that asserts all previous identities; pulls both digests and requires `linux/amd64` plus the source revision label | new files only |
| `activate` | Compose unchanged since `plan`; at least 300 MiB plus the API memory limit available; operational snapshot; installs the staged file; starts the new API colour beside the live one, then edge, under one 300-second real-health deadline, then retires the old colour under a separate 60-second bound; on failure restores the rollback file with one separately bounded attempt; requires unchanged watcher, tunnel and Kuma container IDs and restart counts and healthy validation services; rerunning on an active release reports `already_active` | live Compose |
| `verify` | public `/readyz` serves the planned dataset identity; for rank bundles the sampled code's page shows the expected rank and, with `--chromium`, the desktop and mobile rank acceptance runs; writes `activation-receipt.json` on the host (with the host's own activation time) and locally | receipt only |
| `rollback --revision <sha>` | accepts only that candidate or its exact retained prior Compose; restores both validation services; requires healthy API/edge, expected running images and unchanged operational services; checks public readiness and homepage before reporting complete rollback | live Compose |
| `prune [--keep n] [--apply]` | lists, or with `--apply` removes, unreferenced images, bundles and staged archives | deletes only with `--apply` |

Plans, receipts and screenshots stay in the ignored `test-output/` tree.

### Failure Diagnostics And Explicit Recovery (#162)

Host refusals use a bounded validated JSON envelope even when SSH exits nonzero.
The caller preserves its error and structured recovery details; a failed process
cannot turn a success-shaped response into success. Empty or invalid responses
remain explicit transport/protocol failures, not inferred authentication errors.

Compose stdout and stderr are drained together with a 256 KiB output ceiling
and a command deadline capped by the remaining shared startup budget.
Timeout/output exhaustion kills the command process group. Raw
output is discarded: retained records contain outcome, exit code, elapsed time,
byte count and allowlisted failure classes only. This avoids retaining paths,
environment values or credentials printed by dependencies. A generic command
failure remains generic if no known class matched; it is never guessed to be
a timeout. The actual causes of the earlier #161/#164 failures remain unknown.

`compose-operations.log` and `rollback-operations.log` are private bounded JSON
records, written on success or failure. Each keeps at most one predecessor as
`*.previous.log`. `rollback-result.json` records both service states (including
created/missing), running-image agreement, operational isolation and the explicit
recovery command. `rollback-ob.json` preserves the original operational baseline
across retries. Stopped containers are inspected too, so an unstarted edge cannot
disappear from the result. A missing, unhealthy or wrong-image service prevents
success, even if Compose exits zero. Failed activation retains its own failure
details alongside the result of its single automatic restoration attempt.

For an incomplete rollback, inspect the returned fixed-field diagnostics and
resolve the identified failure, then explicitly repeat:

```sh
uv run python -m scripts.deploy_validation rollback --revision <failed revision>
```

The repeat is idempotent for the retained prior Compose, but refuses unrelated
live Compose or a changed operational baseline. No automatic unbounded retry or
watcher/tunnel/monitoring restart is used. The host reports `restored` only after
both services are healthy with expected images and unchanged operational
identities/restart counts. Its public-ingress field is `not_checked`; the local
command probes public `/readyz` and `/` before emitting `rolled_back`. A public
failure reports restored local state and failed ingress rather than complete
recovery. Automatic activation restoration also leaves public ingress explicitly
unchecked; it remains a failed activation requiring operator verification.

### Bounded Startup Readiness (#181)

The 2026-10-12 activation incident showed that Compose may abort on an initial
unhealthy result before its wait timeout. An isolated candidate reached readiness
after 173.15 seconds under the existing one-CPU/512 MiB limits, with no OOM or
restart and observed CPU/I/O pressure. The source of that contention remains
unidentified. A five-minute owner-approved wait then enabled activation.

Activation and rollback now share the same explicit readiness path: API first,
then edge, one 300-second deadline per attempt including launches and inspections.
The exact prior Compose bytes and health policy survive rollback. A created but
unstarted container is valid pre-start state; after launch, missing healthchecks,
missing/duplicate containers, exits, OOMs, new restarts and identity changes fail.
The API must remain healthy while the edge starts. Diagnostics retain only fixed
fields, including the phase and which services were observed initially unhealthy.

Deterministic tests exercise deadline exhaustion and process/state failures.
The disposable container probe additionally forces initial API unhealthy status,
injects a partial edge restoration failure, retries the exact prior Compose and
checks HTTP readiness and three unchanged operational sentinels. Local synthetic
checks do not establish production contention performance.

Production acceptance: the first activation on the permanent path, release
`736ba9f` at 2026-10-13T14:09:23Z, observed the API initially unhealthy (the
pattern that aborted the 2026-10-12 activations near 160 seconds) and completed
the edge phase in 212.7 seconds of the 300-second deadline, exit 0, with no
failure class and no rollback. Watcher, tunnel and Kuma kept their IDs and restart
counts. This is one activation under the host load of that moment, leaving about
87 seconds of headroom; the 2026-10-12 contention source remains unidentified.

### Startup Work Before Readiness (#189)

The next activation, `680476d` with a freshly uploaded bundle, needed 267.6 of
300 seconds. The host log showed about 203 seconds between container start and
the first warm-up step, against about 5 seconds locally. Before readiness the API
opened four pool connections, and each re-hashed the whole ~445 MB database.
Page cache counts against the 512 MiB container limit, so the file could not stay
cached beside the process and each hash plausibly re-read the VPS disk; a cold,
just-uploaded bundle made it worse. Characteristics re-validation also scanned
all evidence once per group (78 million string strips).

The database is now hashed once per process; later connections accept it only
while its device, inode, size, mtime and ctime are unchanged, so a rewritten or
replaced file is hashed again and refused. Evidence lookup is indexed in one pass
with identical interpretation output (fingerprinted on all five real sheets).
Every validation still runs. Under the production limits locally, readiness fell
from about 12 to about 8.5 seconds. The API now logs fixed-field `api_startup`
timings (`pool_ms`, `trees_ms`). Since #477 it also logs `conditions_check`:
`receipt` when the start trusted the build's check of the JGP conditions, `full`
when it ran the check itself, `none` for a bundle without conditions tables.

On the host, release `f9a0a72` (2026-10-13) reached `api_startup` 87 seconds
after container start (pool 59.4 s, trees 6.1 s) against about 203 before, and
the edge transition took 120.5 of 300 seconds against 267.6; the API was never
unhealthy. That activation reused the bundle installed an hour earlier, so the
page cache may have been warm; a freshly uploaded bundle records the cold case
in the same log.

### Warm Before The Edge Moves (#332)

Release `470a4ac` (2026-11-04) reached `api_startup` 147 seconds after container
start (pool 99.6 s for the 730 MiB database, trees 9.5 s), so readiness cannot
take more work before the 120-second health grace. The edge moved 53 seconds
after readiness; the first public verify requests then took 2.9 to 6.8 seconds
and two code pages and one search answered `query_timeout`, while the same calls
took 2 to 16 ms a minute later. Startup reads the whole file, but on the 2 GiB
host, with two APIs running during the transition, the pages it read did not
stay cached until traffic arrived.

After the grouping warm-up the API now runs five searches and three code pages
through the real request paths and deadline, retrying an item that times out
(the pages it read stay cached) at most five times, and then reports
`search_warm` on `/readyz`. It reads last, just before the edge moves, the index
levels and JGP membership that every later request shares. With the page cache
dropped after startup, that warm set cut what six unseen searches and four
unseen code pages read from disk from 56.5 MiB to 4.9 MiB (local, in process).
Under only the 512 MiB container limit a local start keeps about 225 MiB of the
database cached with or without the warm set, so the local stack cannot show
the host's cold start. The host can: the next release, `9d34f58` (2026-11-04),
returned `search_warm` `warm` after a 160-second transition. Its API logged the
search warm-up answering all eight items in 8.2 seconds after an 81-second
startup, and the first public requests after the edge moved took 17 ms to
1.07 s with no 5xx; `verify` passed on its first run.

Local regression evidence covers nonzero remote refusals, partial restoration,
missing edge despite a successful Compose exit, unrelated Compose refusal,
changed operational baseline on retry, bounded timeout/output capture and the
public-ingress success gate. The real disposable API/edge smoke injects failure
after API restoration while the dependent edge is `created`, then repeats
rollback and verifies both healthchecks plus HTTP readiness/homepage. Three
inert operational sentinels retain IDs/restart counts. This smoke runs in the
validation-image CI workflow. It does not fault-inject production.

### Colour Activation Without Downtime (#192)

Until #192, activation recreated `reference-api` in place, and the edge
returned 502 for the whole API startup: 87 to 270 seconds on the host. Uptime
Kuma recorded 502 episodes on 2026-10-09 through 2026-10-14. Those on 2026-10-13
and 2026-10-14 matched release activations, and each sent Telegram down/up
alerts.

The API now alternates between `reference-api-blue` and `reference-api-green`.
Each colour is alone on its own internal network (`reference-blue`,
`reference-green`) under the alias `reference-api`. The edge image and its
`proxy_pass http://reference-api:8081` are unchanged: nginx resolves the name
once at startup on the only API network the edge joins. The legacy
`reference-api` service on `reference` is accepted as the starting colour, and
the first activation moves it to blue.

One transition serves activation and rollback:

1. start the target API beside the live one (the live API keeps serving
   through the old edge) and wait for real health;
2. recreate the edge on the target colour's network and wait for real health;
3. stop (10-second grace) and remove every API container that the live Compose
   no longer defines, under a separate 60-second bound. Retirement is cleanup
   after real health, so it never consumes the startup deadline; without room
   for two APIs, rollback retires first and the 300 seconds start afterwards.

The shared 300-second deadline, fail-closed process checks, exact prior Compose
rollback and operational isolation are unchanged. Retirement happens only after
both new services are healthy, so a failed activation restores by reusing the
untouched previous API and edge. A retained superseded colour fails the
`restored` check. The edge shares a network with exactly one API, so one edge
never mixes colours. A retired colour's empty internal network may remain; the
next activation of that colour reuses it.

The edge recreation remains a short interruption. The disposable container
smoke (`scripts/smoke_validation_rollback.py`) starts a candidate API that
waits 10 seconds before serving and polls edge readiness every 100 ms. On
2026-10-16 locally: 184 probes, longest unready interval 0.5 seconds, legacy API
retired after the new edge was healthy, and the partial-rollback recovery passed
with both colours. Production overlap costs one extra API (memory limit 512 MiB)
on the one-CPU host while the candidate starts, so responses may slow but not
fail.

The first production activation (`2b6e26b`, 2026-10-19) kept the API startup
outage-free: Uptime Kuma (60-second interval) recorded no down beat, and the
whole transition took 107.4 seconds. An external probe at one request per second
saw about 24 seconds of 502 during the edge recreation, against 87 to 270 seconds
before #192 and 0.5 seconds in the local smoke. The owner accepted this short
edge window as a known limit; no edge overlap is planned. `b0dee0d` activated
the same way the same day.

### Failed-start Diagnostics (#198)

Two of the first four colour activations rolled back because the new API exited
during startup (2026-10-16 `2b6e26b` and 2026-10-19 `b0dee0d`). The second exited
with code 3, Uvicorn's lifespan failure, 72 seconds in, during the reference
pool load, without an OOM kill; the retry succeeded both times. The cause is
unknown: the `local` log driver deletes logs with the container that rollback
removes, and Uvicorn runs at `--log-level critical`.

The API now logs `{"event": "api_startup_failed", "error_class": ...}` on a
startup exception, the class name only and never the message or traceback. When a
candidate fails the startup check, the host reads its last 200 log lines and its
cgroup `memory.events` under a separate 10-second bound before rollback, and
keeps `candidate`: running, OOM flag, restarts, the validated `error_class`, and
the `max`, `oom` and `oom_kill` counters. A missing log or cgroup file leaves
`null` and never changes the outcome. Raw log lines are not kept.

### Data-Only Stages (#141 Phase C)

`stage-data` stages a new database under the live API and edge images, code
revision and Compose topology; it copies a bundle directory instead of an
upload and pulls no image. Its stage key is `data-<database SHA-256>`, used
for `validation-stage/`, `validation-rollback/`, `activate`, `receipt` and
`rollback --revision`. `inspect` keeps reporting the code revision as
`live_revision`, adds the stage as `live_stage` and lists the live bundle's
release identities as `live_sources`; `plan` refuses a bundle without all of
them. The processor runner calls these functions in-process under the
deployment lock it already holds.

### Tunnel Updates (#270)

`scripts/deploy_tunnel.py` replaces only the `cloudflared` image, its
configuration file, or both, for example a Cloudflare security release or a
change to `infra/ansible/templates/cloudflared-config.yml.j2` (#438), under the
same deployment lock. The digest must
first be the pin in `infra/ansible/templates/minos-compose.yml.j2` on remote
`main`; `site.yml` and CI carry the same digest. Dependabot reads none of
these files, so `packaging/runtime-pins/Dockerfile` names the image with its
tag for Dependabot, and a test requires every pin to equal it (#273): a
Dependabot PR fails until the other pins move with it.

`scripts/smoke_tunnel_deploy.py` runs activation, automatic recovery, failed
recovery followed by explicit rollback, and a clean activation and rollback
against Docker Compose in CI, each for an image release and for a
configuration-only release, with a stand-in image that answers the cloudflared
commands (the real `tunnel ready` needs a connected tunnel). It also checks the
premise of rollback's `--force-recreate`: Compose leaves an unhealthy container
on unchanged configuration in place, and a running container keeps reading the
file it started with after the bind-mounted file is replaced. Staging's pull,
platform, version and ingress checks run only against the real image.

```sh
uv run python -m scripts.deploy_tunnel plan --plan test-output/tunnel/<release>/plan.json \
  --version <version> --public-status
uv run python -m scripts.deploy_tunnel stage --plan test-output/tunnel/<release>/plan.json
uv run python -m scripts.deploy_tunnel activate --plan test-output/tunnel/<release>/plan.json
```

- `plan` takes the revision from remote `main` and the image from that
  revision's template pin unless `--revision` or `--image` is given, and
  prints both (#272), so no one retypes a SHA or digest. It renders the
  cloudflared configuration from that revision's template with the host's
  `cloudflared_tunnel_id` (the materialized host variables) and
  `--public-status` or `--no-public-status`, the
  `uptime_kuma_public_status_enabled` value `site.yml` last applied (`true`
  since the public status page went live). It records the candidate
  configuration SHA-256 next to the live configuration and Compose SHA-256 and
  prints whether the image and the configuration change. It refuses a digest
  that is not the pin on remote `main` or a revision without a successful full
  main CI run (push or dispatch). A release that changes only the
  configuration keeps the live, pinned image and is valid; one that changes
  neither is refused at `stage`.
- `scripts/tunnel_config.py` is the renderer. It accepts only the constructs
  the template uses, with Ansible's template defaults, and refuses any other;
  CI renders the template with Ansible and with this renderer for both
  status-page settings and requires identical bytes, so `site.yml` and the
  release install the same file.
- `stage` re-renders the configuration and requires the planned SHA-256, then
  sends the bytes inside the host program on standard input, never as an
  argument. It refuses unless all five services are healthy and the live
  configuration still has its planned SHA-256, keeps the previous
  configuration bytes and the live file's owner, group and mode, pulls the
  image, and checks without network that it is `linux/amd64`, that its binary
  reports the planned version and that it validates the candidate
  configuration (`tunnel ingress validate`). Its write-once records stay in
  `tunnel-stage/<SHA-256 of image, compose and both configurations>/`, so a new
  plan after any Compose or configuration change starts fresh, and `prune`
  keeps their cloudflared images. Receipts and printed results carry configuration
  hashes, never contents.
- `activate` installs the staged configuration with the live file's owner,
  group and mode and writes the staged Compose, which differs only in the
  `cloudflared` image, then recreates only that service (`--no-deps
  --force-recreate --wait`, 120 seconds): a configuration-only release leaves
  the Compose unchanged, and a running container never reads a replaced file.
  It requires every other container unchanged with the same restart count, all
  five healthy and the new tunnel on the planned image. On failure it restores
  the previous configuration, Compose and tunnel. The workstation then records
  the host receipt and requires public `/readyz` within five paced probes; if
  they fail, the new tunnel stays in place: check `activate-receipt.json`,
  probe again, or roll back.
- `rollback --plan` restores the exact previous configuration and Compose
  bytes and recreates the tunnel, judging the other services as they run at
  rollback time. It works while the live Compose and configuration are each
  the staged previous or candidate file.

There is one tunnel instance, so the public site is unreachable while it
restarts, up to its 20-second stop grace period plus the new connection.
Administrative SSH uses the tailnet and is unaffected. A validation `rollback`
accepts only its candidate or retained Compose, so after a tunnel update it
refuses releases deployed before it, exactly as after a watcher release. It
works again once `deploy_tunnel rollback` restores the prior bytes or the next
validation deployment starts from the new Compose; run that deployment soon
after a tunnel update.

### dane.gov.pl Egress (#349)

The watcher reads the `dane.gov.pl` listing through the `minos-dane-gov`
Worker ([operations](../v0.0.1/operations.md#polish-egress-for-danegovpl-349)).
`deploy_watcher` installs the Worker origin and key with a watcher release,
the same way the one-time R2 migration installed the R2 key
([R2 migration](r2-migration.md)). `site.yml` is not run over the live host
for it. Order: deploy the Worker and its secret, smoke it from the host with
the release's key file (the host file does not exist yet), then release the
watcher. A watcher with a key the Worker does not hold fails
every NFZ run with 403.

```sh
uv run python -m scripts.deploy_watcher plan --plan <dir>/plan.json \
  --revision <main sha> --image <published watcher digest> \
  --publish-run <publish run id> \
  --dane-gov-proxy-origin https://<worker-host> \
  --dane-gov-proxy-key <tmp>/dane-gov-proxy-key
uv run python -m scripts.deploy_watcher stage --plan <dir>/plan.json \
  --dane-gov-proxy-key <tmp>/dane-gov-proxy-key
uv run python -m scripts.deploy_watcher activate --plan <dir>/plan.json
```

- The key file comes from 1Password into a private temporary directory, mode
  `0600`, holding only the key and at most one trailing newline. `plan` records
  the origin and the key's SHA-256, never the key.
- `stage` uploads the key by `scp` into root's home directory and refuses it
  unless it is a private root-owned regular file with the key schema and the
  planned digest. It deletes the upload, stages a copy owned like the R2 key
  (root, the watcher secrets group, `0440`), and runs the isolated preflight
  with the new image, the proxy environment and the staged key.
- `activate` saves any live key, installs
  `/etc/minos/watcher/dane-gov/proxy-key` beside the R2 key directory, writes
  the Compose with `MINOS_WATCHER_DANE_GOV_PROXY_ORIGIN`,
  `MINOS_WATCHER_DANE_GOV_PROXY_KEY_FILE` and the read-only mount, and starts
  the new watcher. A failed activation or an explicit `rollback` restores the
  previous Compose and the previous key, or removes a first-installed one.
- Later watcher releases keep the origin, mount and key from the live Compose.
  A key rotation passes the same flags, with the new key file and the same
  origin, to the next watcher release; `stage` refuses an image the watcher
  already runs, so it needs a newly published image.
- The maintenance Ansible template does not render this mount. A host rebuilt
  from `site.yml` reads `dane.gov.pl` directly until this release runs again.

### RSK Egress (#510)

The watcher reads RSK through the `minos-rsk` Worker
([operations](../v0.0.1/operations.md#polish-egress-for-rsk-510)). Its origin and
key are installed exactly like those of `dane.gov.pl` above, with their own
flags. The key goes to `/etc/minos/watcher/rsk/proxy-key`. Deploy and smoke the
Worker first.

```sh
uv run python -m scripts.deploy_watcher plan --plan <dir>/plan.json \
  --revision <main sha> --image <published watcher digest> \
  --publish-run <publish run id> \
  --rsk-proxy-origin https://<worker-host> \
  --rsk-proxy-key <tmp>/rsk-proxy-key
uv run python -m scripts.deploy_watcher stage --plan <dir>/plan.json \
  --rsk-proxy-key <tmp>/rsk-proxy-key
uv run python -m scripts.deploy_watcher activate --plan <dir>/plan.json
```

The `dane.gov.pl` flags are not needed again: its origin, mount and key stay as
they are in the live Compose. One release can carry both pairs of flags, and a
rollback restores both keys.

### Uptime Kuma Updates (#274)

`scripts/deploy_kuma.py` replaces only the `uptime-kuma` image under the same
deployment lock. Kuma's state lives in `/var/lib/minos/uptime-kuma`, which a
new release may migrate, and Ansible ties that data to one image through
`.minos-image-reference`, so the release also moves the data. The digest must
be `uptime_kuma_image_reference` in `infra/ansible/site.yml` on remote `main`.
The Compose template, the Kuma bootstrap Compose and CI carry the same
multi-arch digest, and `packaging/runtime-pins/Dockerfile` names it with its
tag for Dependabot, so a Dependabot PR fails until the other pins move with it.

```sh
uv run python -m scripts.deploy_kuma plan --plan test-output/kuma/<version>/plan.json \
  --version <version>
uv run python -m scripts.deploy_kuma stage --plan test-output/kuma/<version>/plan.json
uv run python -m scripts.deploy_kuma activate --plan test-output/kuma/<version>/plan.json
```

- `plan` works as for the tunnel: revision and image default to remote `main`
  and its pin, and the live Compose SHA-256 is recorded. A plan file is
  write-once, so plan again at a fresh path after any Compose change. When the
  tunnel and Kuma are released together, activate the tunnel first, then plan
  Kuma.
- `stage` refuses unless all five services are healthy, the live Kuma runs the
  live Compose image and the data marker names that image. It pulls the
  candidate and checks without network that it is `linux/amd64`, runs as
  `node` and reports the planned version in `/app/package.json`. It also needs
  free disk for one more copy of the data, plus 300 MiB, on both the data and
  the stage filesystem. Records stay in
  `kuma-stage/<digest>-<compose SHA-256>/`, and `prune` keeps their Kuma images.
- `activate` stops Kuma, copies the stopped data directory with `cp -a` to
  `kuma-stage/.../data`, rewrites the marker with the planned image, writes
  the staged Compose and recreates only Kuma (`--no-deps --wait`, 180
  seconds). Every other container must stay unchanged, all five healthy and
  Kuma on the planned image. On failure, once the candidate has started,
  recovery stops it, puts the copy back and starts the previous image;
  `data_restored` in the recovery says which happened. If the candidate never
  started, the copy is set aside as `data-unused-<time>`, so a later rollback
  cannot rewind the data the previous image kept writing. A retry takes a new
  copy. A Kuma container that was created but never started counts as stopped.
- `rollback --plan` puts the copy back and recreates the previous image. Kuma
  then holds its data as at activation: monitors, heartbeats or settings
  written since are discarded. The replaced directory stays in
  `replaced-rollback-<time>` in the stage directory. The copy is used once, so
  a second rollback only recreates the previous image. Rollback accepts only
  the staged previous or candidate Compose: once a validation, watcher or
  tunnel release changes the live Compose, it refuses, and the way back is a
  new Kuma release of the previous digest (which needs that digest pinned on
  `main` again).
- After a rollback the data marker names the previous image while `main` pins
  the new one, so `site.yml` refuses to run until either a new Kuma release
  succeeds or every Kuma pin is reverted to the previous digest. That is the
  intended guard: Ansible never starts an image the data was not released to.

Each release briefly stops Kuma: the status page is down and watcher pushes
fail without blocking the watchers (Kuma treats a missing push as down after
its interval). The stage directory holds a full copy of Kuma's data, including
credentials and push tokens: refresh the encrypted off-host backup (see
`docs/v0.0.1/operations.md`) after the release, then remove the stage
directory. `scripts/smoke_kuma_deploy.py` runs the release in CI against real
Kuma images: the previous release creates SQLite data, a candidate that writes
to it and never becomes healthy is recovered from the copy, and the pinned
release activates and rolls back with the data intact.

### Retention

`prune` keeps:

- every image or bundle whose digest appears in the live `compose.yaml`;
- the rollback chain: `validation-rollback/<live revision>`, then the rollback
  file of the release it restores, until it holds `--keep` code releases (1 to 5).
  Data updates (`data-<database SHA-256>`) on the way are kept and not counted
  (#497). Until then the processor's own cleanup after the first data update
  deleted the release before the code release. Each data update keeps its bundle
  until the cleanup after the next code release. The processor uses this once its
  host copy is installed again;
- everything referenced by the maintenance Compose files `rollback/`,
  `candidate/` and `*.compose.yml` (maintenance edge, Kuma bootstrap);
- everything referenced by the newest stage of each separate service, judged
  within each of `watcher-stage/`, `tunnel-stage/`, `kuma-stage/` and
  `catalog-deploy/`. Newest is the latest record time; a stage without
  `prepared.json` never outranks a complete one;
- from older stages of those services, only the images that are not the
  reference API or the validation edge, such as the watcher, cloudflared or
  Kuma image (#498). A service rollback runs only while the live Compose is
  that stage's own previous or candidate file, and a service release never
  changes the API, the edge or the bundle, so it needs only the live ones;
- every image used by any container, running or stopped, and every image
  without a registry digest.

The dry run lists every image, bundle and archive that would go, and the
`older_stages` that no longer keep an API image, edge image or bundle.
`bundle_bytes` and `archive_bytes` are exact file sizes. Images share layers, so
the total is a range: `freed_bytes_min` counts only layers no other image uses,
`freed_bytes_max` adds up full image sizes. With `--apply` the event instead
carries the measured `free_bytes_before` and `free_bytes_after`.

All other images are removed, which covers stale watcher images as well as old
validation releases. Unreferenced bundles, interrupted `.partial` installs and
staged `bundle.tar.gz` copies are removed too; small stage records, logs,
receipts and older rollback files remain as history. `docker image rm` runs
without `--force`, so an image still in use is never deleted. Never replace this
with `docker image prune -a` or `docker system prune -a`: they would delete the
rollback images, and rollback would then need the registry mid-incident.

### Permissions

The owner instructs every production update. An agent runs the tool only after
that instruction, through exact Claude Code permission rules for
`uv run python -m scripts.deploy_validation` subcommands; production reads,
deploys and deletions are separate classifier categories, so `prune --apply`
may need its own approval.

### Verification Of The Tool

`tests/unit/test_validation_deploy.py` runs every host command for real against
a temporary root and a stateful fake Docker CLI
(`tests/fixtures/fake_docker.py`): staging, resume, activation, failed
activation with restore, an operational restart during activation, changed
live Compose, a wrong image build, rollback, lock exclusion, and prune
selection and application. Targeted mutations of the previous-identity check,
the failure restore, rollback-chain retention and operational isolation each
fail the suite. The host program is also checked against Python 3.12 grammar.

### Boundaries

- Not a substitute for #41 signatures and receipt chain or #27 cutover and
  measurements; fold it into #27 when that lands.
- No load, stress or profiling on the host.
