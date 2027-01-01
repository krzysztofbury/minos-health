# Vendored JavaScript

## MiniSearch

Vendored upstream UMD build of MiniSearch 7.2.0 (MIT), with its original license.
No network/CDN or npm runtime dependency is required.

Source: <https://registry.npmjs.org/minisearch/-/minisearch-7.2.0.tgz>

The npm registry SHA-512 integrity was verified before extracting exactly
`package/dist/umd/index.js` and `package/LICENSE.txt`. The build script pins
their SHA-256 identities and rejects local modifications. Update the version,
review the upstream license, refresh both hashes and run the catalog contract
and browser tests when upgrading. Do not modify the vendored search algorithm.

`scripts/build_catalog_assets.py` concatenates the library and
`apps/web/sources.js` into the existing deployed `/sources.js` asset. This keeps
the current CSP, exact routes and atomic edge activation/rollback inventory
unchanged. Generated assets are checked for drift in CI.

## Plausible tracker

Plausible's own published package `@plausible-analytics/tracker` 0.4.7 (MIT),
unchanged, with its original license (#473).

Source: <https://registry.npmjs.org/@plausible-analytics/tracker/-/tracker-0.4.7.tgz>

- npm registry integrity, verified before extracting `package/plausible.js` and
  `package/LICENSE.md`:
  `sha512-majmq1uion4uLo88Tr0eMCMfi7TY00okp3I0Vql9egFaAz6DYCW4bJaV3t5LB3BfcvW5exJpmqzROU0a1b6nAA==`
- SHA-256 of `plausible-tracker-0.4.7.js`:
  `0596d54f47f1e0d6af83f932d59fdbc7337f80132daa3d4ad3aaf3c937e8b34c`

`scripts/build_catalog_assets.py` pins both files, joins them with
`apps/web/plausible-init.js` and writes the served `/plausible-init.js`. Our
rules (paths, events, opt-out) live only in `apps/web/plausible-init.js` and use
the package's documented options. Do not edit the package.

Update it only when Plausible announces a change that stops old versions or
fixes a security fault. There is no schedule. To update:

1. Download the new `.tgz` from the npm registry, compare its SHA-512 with the
   registry's `dist.integrity`, and read the difference in `plausible.js` and the
   license.
2. Replace the two files here, put the new version in the file name, and change
   the name, version and SHA-256 values in `scripts/build_catalog_assets.py`,
   this file and `NOTICE.md`.
3. Run `uv run python scripts/build_catalog_assets.py` and
   `node --experimental-vm-modules --test tests/js/plausible.test.mjs`, which
   pins the content of every request.
