# Minos Health On Android (Spike)

An app that answers dictionary search and the JGP Gruper with no network, from
the same SQLite bundle the website serves. It is a spike: nothing is published,
and the open decisions below come first.

## How It Works

```text
Compose screens ─┐                      ┌─ minos.db, manifest.json, review.txt
WebView pages ───┴─ minos_mobile.Engine ┴─ morphology.db
                    (the FastAPI app, in process, no socket)
```

- **One engine.** `engine/minos_mobile` runs the repository's own Python
  package on the phone through [Chaquopy](https://chaquo.com/chaquopy/) and
  calls its ASGI application in memory. No grouping, point or search rule is
  written a second time. `tests/integration/test_mobile_engine.py` compares the
  phone's answers with the site's byte for byte and runs the golden cases.
- **Native where it helps.** Search, the Gruper form with its pickers and
  result, navigation, back gesture, share sheet, app shortcuts, background
  updates and "Szukaj w Minos" in the text-selection menu of other apps.
- **The site's pages for the rest.** Code cards, dictionaries, JGP catalogue
  and rule sheets, comparisons, sources, and the full Gruper form (several
  wards, settlement products) are the site's rendered pages in a WebView.
  Every request is answered on the phone; any other host is refused.
- **Private by construction.** A query or a case stays in memory. Neither is
  stored, logged, backed up or sent. Only `data/Updater.kt` opens a connection.

## Data And Updates

Sync is one way. The phone downloads a whole package, checks it in a staging
directory, and moves it into place. The running bundle changes only at the next
start or when the user taps "Włącz teraz". A bundle the engine refuses gives way
to the previous one.

The website must publish three files, which it does **not** do yet:

| Path | Content |
| --- | --- |
| `/mobile/v1/release.json` | dataset ID, schema, build time, SHA-256 and size of each file |
| `/mobile/v1/release.sig` | ECDSA P-256 signature over the exact bytes of `release.json` |
| `/mobile/v1/data.zip` | the package, served with `Range` support |

A daily check on unmetered Wi-Fi reads the two small files and downloads the
package only when it is newer. A package can also be opened from a file, for a
hospital with no internet at all. Release builds accept only signed packages;
debug builds also import unsigned ones.

Make a signing key once and keep the private half out of the repository:

```sh
openssl ecparam -name prime256v1 -genkey -noout -out release-key.private.pem
openssl ec -in release-key.private.pem -pubout \
  -out apps/mobile/android/app/src/main/assets/release-key.pem
```

Package a promoted bundle:

```sh
uv run python scripts/build_mobile_package.py --bundle BUNDLE \
  --output minos-data.zip --signing-key release-key.private.pem
```

## Build

Needs JDK 17+, Android SDK 37.1, NDK 28, Python 3.14, uv, Rust with the
`aarch64-linux-android` and `x86_64-linux-android` targets, maturin and CMake.

```sh
export ANDROID_NDK_HOME=... LC_ALL=C.UTF-8
apps/mobile/android/native/build-wheels.sh        # once per dependency change
apps/mobile/android/native/build-wheels.sh minos  # after a change in src/minos
uv run --with fonttools --with brotli python scripts/build_mobile_web.py
cd apps/mobile/android
./gradlew :app:testDebugUnitTest :app:assembleDebug
```

On a device or emulator, `OfflineJourneyTest` searches, groups a case and opens
a JGP page. It uses a package of the synthetic test bundle:

```sh
adb push minos-data.zip /data/local/tmp/
./gradlew :app:connectedDebugAndroidTest
```

`requirements.txt` pins the phone's Python dependencies and must follow
`uv.lock`. `LC_ALL` matters: Python 3.14's virtual environment contains a file
named with a non-ASCII letter that Gradle cannot read under the C locale.

## Known Limits

- **WebView pages are not proven on a device yet.** The stock WebView 113 of the
  Android 14 x86_64 emulator image crashed under software emulation even on a
  one-line page. The pages were crawled in desktop Chromium with the app's
  assets, script, policy and engine instead. When a renderer dies on a phone,
  the app stays open and offers to load the page again.
- **Live source checks need the site.** The sources page shows its diagram and
  schedule offline, and says that the current status is unavailable.
- **Time budgets are longer.** The site stops a query after 2.4 seconds to
  protect other visitors. The phone allows twenty times that, so a slow
  processor costs seconds rather than results.
- **Misspelled words.** The Polish analyzer has no Android build, so the
  package carries its answers for every inflected form of every word in the
  bundle. A real Polish word unrelated to anything in the bundle is treated as
  unknown and may be offered a spelling correction the site would not offer.
  The site and phone agree on all results for words the bundle knows.
- **Real data is unmeasured.** Start time, memory and search latency were
  observed only with a small synthetic bundle. The debug build lists its own
  timings at the bottom of the Dane tab; it keeps durations, never queries.
- **Only the debug build exists.** No release signing, store listing, CI job or
  accessibility audit with TalkBack.

## Open Decisions

The owner chose this native app over the installable PWA on 2026-12-24
([decision](../../docs/v0.0.1/decisions.md#native-android-client-2026-12-24)).
Still open before a public release:

1. The [commercial model](../../docs/v0.0.1/decisions.md#phased-offline-and-commercial-model)
   reserves offline calculation for licensed organizations. This app includes the
   full Gruper offline without an entitlement.
2. The RSK ICD-10 translation's `CC BY-NC-SA 3.0 IGO` scope must be cleared
   before any downloadable data is published
   ([licensing](../../docs/v0.0.1/data-and-licensing.md)). ICD-11 has its own terms.
3. Publishing the package needs an edge route, storage and a signing procedure.

## iOS Later

The engine, package format, update contract and web pages carry over: CPython
3.14 supports iOS as an embedded framework. The Compose screens do not; the
three Kotlin packages `data`, `engine` and `ui` mark what a Swift app would
write again.
