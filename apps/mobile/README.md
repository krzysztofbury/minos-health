# Minos Health On Android (Spike)

An app that answers dictionary search and the JGP Gruper with no network, from
the same SQLite bundle the website serves. It is a spike: nothing is published,
and the open decisions below come first.

[RELEASE.md](RELEASE.md) lists what is done, what waits for the owner, the Google
Play steps, and what hospital users still miss.

## How It Works

```text
:app  Compose screens ── EngineHost ── :reference  Kotlin rules ── minos.db
                                       (the site's own SQL)        morphology.db
```

- **Native Kotlin.** The owner chose each platform's own technology over Python
  on the phone. `android/reference` is a plain Kotlin module that searches,
  groups and reads pages. It runs the SQL in `database/reference` and the
  vocabulary in `src/minos/store/data`, packed at build time.
- **Two copies of the rules, one guard.** The Python engine stays canonical.
  `scripts/build_mobile_parity.py` records its answers over a full-size
  synthetic bundle, and the Kotlin tests must give the same ones. The `Mobile`
  workflow runs this on every pull request that touches either side.
- **Search in memory.** The package carries each dictionary's names and words as
  packed arrays (`morphology.db`, package format 2), so a search asks the
  database only for the rows it shows. On a desktop JVM with the real names a
  typed letter takes 1.4 ms on average instead of 9.4 ms; phones are not
  measured yet. Vector (SIMD) instructions could save at most 8% of the rest,
  and Android gives Kotlin no access to them, so they are not used.
- **Native screens.** Search, Gruper, dictionaries, code cards, JGP catalogue,
  group cards, catalogue changes and source licences, with system pickers, back
  gesture, share sheet, app shortcuts, background updates and "Szukaj w Minos"
  in the text-selection menu of other apps.
- **Points first.** Every search result shows what its JGP groups are worth.
  One list leads with the surest matches; corrected or partial ones wait behind
  a tap. While a word is unfinished the app offers its completions. Like the
  site, it never reads the start of a known word as a misspelling.
- **Private by construction.** A query or a case stays in memory. Neither is
  stored, logged, backed up or sent. Only `data/Updater.kt` opens a connection.

## Data And Updates

Sync is one way. The phone downloads a whole package, checks it in a staging
directory, and moves it into place. The running bundle changes only while the
app is out of sight with no case in Gruper, or at the next start. A bundle the
app refuses, or dies twice while opening, gives way to the last one that worked.
With nothing to fall back to, the Dane tab offers to try again and the same
release is fetched once more. File hashes are checked at install, not at every
start.

`model/DataUpdate.tla` is a TLA+ model of these steps. TLC checks it in the
`Mobile` workflow with the process killed between any two of them, two releases
and files that go bad: no open file is removed, a phone that has worked keeps a
bundle that works, data never change under a result, and every start ends. With
`Guard = FALSE` it shows the faults of the design before it. The code follows the
model by hand; the two change together.

```sh
cd apps/mobile/model && java -cp tla2tools.jar tlc2.TLC DataUpdate.tla
```

The edge serves three files from the public directory, and answers 404 for each
until an operator publishes a package. Nothing is published yet:

| Path | Content |
| --- | --- |
| `/mobile/v1/release.json` | dataset ID, schema, build time, SHA-256 and size of each file |
| `/mobile/v1/release.sig` | ECDSA P-256 signature over the exact bytes of `release.json` |
| `/mobile/v1/data.zip` | the package, served with `Range` support |

The user does nothing. The app reads the two small files when it is opened, at
most every six hours, and once a day in the background. A newer package comes by
itself on a network without a data limit. On mobile data it waits for Wi-Fi, and
the Dane tab offers to download it at once and says how large it is.

A package can also be opened from a file, for a hospital with no internet at
all. That is hidden from ordinary users: tap the version line at the bottom of
the Dane tab seven times. Release builds accept only signed packages;
debug and preview builds also import unsigned ones.

### Publishing A Release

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

Publish it, once the site serves that same bundle:

```sh
uv run python -m scripts.publish_mobile_package status
uv run python -m scripts.publish_mobile_package publish \
  --package minos-data.zip --redistribution-cleared
uv run python -m scripts.publish_mobile_package withdraw
```

- `publish` makes every check the phone makes, with the public key the app
  carries, before anything is uploaded. The host then refuses a package whose
  database is not the one the site serves, or that is older than the published one.
- The new release replaces the old one in a single rename. The command then reads
  it back through the public address, including a resumed download.
- `--redistribution-cleared` is the owner's statement that every source in the
  package may be downloaded. Without it nothing is sent.
- `withdraw` removes the files at once. Phones keep what they have installed.
- It changes no container. `publish` and `withdraw` change the live host, so the
  release approval in [AGENTS.md](../../AGENTS.md) applies.
- A data update on the site does not publish a package by itself. `status` shows
  `matches_site: false` until the next one, and phones stay on the older release.

## Build

Needs JDK 17+ and Android SDK 37.1. The fonts are committed;
`scripts/build_mobile_fonts.py` makes them again from the site's.

```sh
cd apps/mobile/android
./gradlew :app:testDebugUnitTest :app:assembleDebug
```

`:app:assemblePreview` makes the build to try on a phone: shrunk and compiled
like a release, signed with the debug key, and able to open unsigned test data.

Compare the app with the site. `LayoutTest` opens every screen on a small phone,
with the largest letters, on its side and on a tablet, and fails on text that is
cut off or a button too small to hit. The second command also drives the real screens
on this computer; add `-Pminos.pictures=DIRECTORY` to keep pictures of them:

```sh
uv run python -m scripts.build_mobile_parity --output /tmp/parity
cd apps/mobile/android
./gradlew :reference:test :app:testDebugUnitTest \
  -Pminos.parity=/tmp/parity -Pminos.package=/tmp/parity/data.zip
```

`OfflineJourneyTest` does a shorter journey on a device or emulator, with the
same package:

```sh
adb push /tmp/parity/data.zip /data/local/tmp/minos-data.zip
./gradlew :app:connectedDebugAndroidTest
```

## Known Limits

- **Gruper takes one ward.** Stays with several wards and settlement products
  open the website, which needs a connection. So do the privacy policy and terms.
- **Left out of the group card:** the site's condition tree, which repeats the
  condition text. "Co się zmieniło?" compares the two sides of a catalogue
  change, without the site's choice of scope and release. That comparison has
  its own test and is not checked against the site's.
- **Not in the app yet from #519:** the "below 18" mark on closed group rows and
  copying a grouping result as text. The search order that came with it is there.
- **One schema.** The app reads bundle schema 14 only. A new schema needs an app
  release first; `tests/unit/test_mobile_reference.py` fails until it is handled.
- **Misspelled words.** The Polish analyzer has no Android build, so the
  package carries its answers for every inflected form of every word in the
  bundle. A real Polish word unrelated to anything in the bundle is treated as
  unknown and may be offered a spelling correction the site would not offer.
  The site and phone agree on all results for words the bundle knows.
- **Real data and phones are unmeasured.** Every check used synthetic bundles.
  Their names are real phrases joined at random, so the app shows "Dane próbne"
  above every screen while a dictionary's licence or notices say "synthetic".
- **Reports have not reached Plausible yet.** The app counts opened screens and
  the place of a crash, without anything typed
  ([decision](../../docs/v0.0.1/decisions.md#privacy-and-observability)). The
  owner must first add the site `app.minoshealth.pl` and the goal `Awaria` in
  Plausible, which silently drops events of an unknown site. Debug builds send
  nothing unless built with `-Pminos.reports=app.minoshealth.pl`. Freezes and
  crashes in native code are not caught; Google Play reports those.
- **No public build exists.** No release signing, store listing or
  accessibility audit with TalkBack.

## Open Decisions

The owner chose this native app over the installable PWA on 2026-12-24
([decision](../../docs/v0.0.1/decisions.md#native-android-client-2026-12-24)).
Still open before a public release:

1. The RSK ICD-10 translation's `CC BY-NC-SA 3.0 IGO` scope must be cleared
   before any downloadable data is published
   ([licensing](../../docs/v0.0.1/data-and-licensing.md)). ICD-11 has its own terms.
2. Who holds the release signing key, and where.
3. Whether each data update on the site should publish a package automatically.
   That would need the signing key, or a second one, on the host.
4. The privacy policy must describe the app's reports, and counting before the
   user agrees needs a legal check. Google Play asks for the same facts.

The owner decided on 2026-12-24 that offline Gruper is free for now, like the site.

## iOS Later

An iOS app will be Swift. The package format, update contract, SQL and recorded
answers carry over, so a Swift port can be held to the same comparison. Sharing
the `reference` module through Kotlin Multiplatform is the alternative to a
third copy of the rules; that choice is open.
