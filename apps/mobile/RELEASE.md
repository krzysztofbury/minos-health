# From Spike To Google Play

What is done, what only the owner can do, how to publish on Google Play, and what
hospital users still miss. As of 2026-12-25. How the app works is in the
[README](README.md).

## Where It Stands

**Done:** search, Gruper for one ward, dictionaries, JGP catalogue and group
cards, all offline; signed one-way data updates; the site's side of those updates;
crash and screen counts with a switch; warnings for January 2027 on the site and in
the app. Every automatic check passes.

**Not tested:**

- the real database, whose size, speed and memory use on a phone are unknown;
- this version on a real phone. The owner tried an earlier one; this one ran on
  an emulator and in tests with invented data;
- a screen reader (TalkBack);
- publishing data from the live host, and the first download from it;
- real users. Nobody has watched a doctor or coder use it
  ([#38](https://github.com/krzysztofbury/minos-health/issues/38)).

## What Waits For The Owner

In this order, because each step blocks the next ones:

1. [ ] **Clear the ICD-10 licence** for downloadable data
   ([licensing](../../docs/v0.0.1/data-and-licensing.md)). Without it no data
   package may be published, and an app without data is empty.
2. [ ] **Open the Google Play account** (below). It can take a month, so start now.
3. [ ] **Make the data signing key** and keep its private half off the server
   ([commands](README.md#publishing-a-release)). Its public half must be in the
   app before the store build, or the app never fetches data.
4. [ ] **Try the test version on a phone**, then once more with the real data.
5. [ ] **Merge and deploy.** Merging changes nothing for users. The January
   warnings and the `/mobile/v1/` addresses go live with the next deployment.
6. [ ] **Publish the first data package** and see a phone download it.
7. [ ] **Add `app.minoshealth.pl` and the goal `Awaria` in Plausible.**
8. [ ] **Update the privacy policy** with the app's reports, and have a lawyer
   check whether counting may start before the user agrees.
9. [ ] **Decide whether Minos is a medical device** under EU rules, with someone
   qualified. Google asks for the answer, and the disclaimer below depends on it.

## Publishing On Google Play

Checked in Google's help pages, as dated 2026-12-18 to 2026-12-24. Read each
linked page again before relying on it.

### 1. Verified Publisher Account

- [ ] Choose an **organization** account. Google
  [requires it for medical apps](https://support.google.com/googleplay/android-developer/answer/13634885?hl=en),
  and a personal one would need
  [12 testers for 14 days](https://support.google.com/googleplay/android-developer/answer/14151465?hl=en)
  first.
- [ ] Get a **D-U-N-S number** for the organization. It is free from Dun &
  Bradstreet and
  [can take up to 30 days](https://support.google.com/googleplay/android-developer/answer/13628312?hl=en).
- [ ] [Sign up](https://support.google.com/googleplay/android-developer/answer/6112435?hl=en)
  and pay the one-time **US$25**. The legal name and address must match the Dun &
  Bradstreet record exactly.
- [ ] [Verify the organization](https://support.google.com/googleplay/android-developer/answer/10841920?hl=en)
  with an official identity document and an official organization document, and
  confirm the contact and developer e-mails and phones with codes.
- [ ] Use a business phone, e-mail and address: Google Play
  [shows](https://support.google.com/googleplay/android-developer/answer/13628312?hl=en)
  the legal name, address, D-U-N-S number, developer e-mail and phone.

### 2. The App In Play Console

- [ ] [Create the app](https://support.google.com/googleplay/android-developer/answer/9859152):
  Polish, app, free, package `pl.minoshealth.app`. The package name can never be
  changed or used again.
- [ ] Let Google generate the
  [app signing key](https://support.google.com/googleplay/android-developer/answer/9842756?hl=en)
  and make an upload key. Google can reset a lost upload key. This is a different
  key from the one that signs the data.
- [ ] Check that the package name is
  [registered](https://support.google.com/googleplay/android-developer/answer/16984799)
  to the account; Google tries to do this by itself.

### 3. The Store Build

- [ ] Add upload signing to the release build. `./gradlew :app:bundleRelease`
  already makes an unsigned bundle of about 8 MB.
- [ ] Set `versionName`, and raise `versionCode` for every upload. The build
  already targets Android 16 (API 36), which
  [new apps must](https://support.google.com/googleplay/android-developer/answer/11926878?hl=en).
- [ ] Ask people with a test version to remove it first. It is signed with another
  key, so the store version cannot replace it.

### 4. Store Listing

- [ ] [Graphics](https://support.google.com/googleplay/android-developer/answer/9866151?hl=en):
  icon 512 x 512, feature graphic 1024 x 500, and 2 to 8 phone screenshots.
  Take them with real data; test data show "Dane próbne".
- [ ] Short description of at most 80 characters, and a full one with
  [both statements Google requires](https://support.google.com/googleplay/android-developer/answer/16679511?hl=en),
  if Minos is not a medical device. A draft to approve:

  > Minos Health nie jest wyrobem medycznym i nie diagnozuje, nie leczy ani nie
  > zapobiega żadnym chorobom. W sprawie porady, diagnozy lub leczenia skonsultuj
  > się z lekarzem.

### 5. App Content

- [ ] [Health apps declaration](https://support.google.com/googleplay/android-developer/answer/14738291?hl=en).
  "Medical Reference and Education" and "Healthcare Services and Management" look
  closest. "Clinical Decision Support" is the owner's call, together with the
  medical device question.
- [ ] Privacy policy link: a public web page, not a PDF. The app already links
  `minoshealth.pl/polityka-prywatnosci`; its text is the owner's step 8.
- [ ] [Data safety](https://support.google.com/googleplay/android-developer/answer/10787469?hl=en):
  the app sends app interactions (which screens are opened) and crash logs.
  Searches, codes and cases stay on the phone, so they are not "collected".
- [ ] The other forms there, such as content rating, target audience and ads
  (there are none).

### 6. Test And Release

- [ ] [Internal test](https://support.google.com/googleplay/android-developer/answer/9845334?hl=en)
  with up to 100 people. It reaches them in minutes and does not need a finished
  listing, so it can start as soon as the account is verified.
- [ ] Install from the store, let the data arrive over Wi-Fi, turn on airplane
  mode, search and group a case.
- [ ] Send to production. Google reviews it before anyone sees it.

The App Store for iPhone waits for the iOS app.

## What Hospital Users Still Miss

From the [comparison of needs](https://claude.ai/artifact/HxuqKs2FmgzypKAvYdXWWe),
which rests on job adverts, surveys and inspection results, not interviews. The
app serves a doctor's quick lookup well and a settlement coordinator's work only
in part. The owner approved the first row only; **the rest are proposals**, in the
recommended order.

| | Gap | Who | Where | State |
| --- | --- | --- | --- | --- |
| 1 | From 1 January 2027 Gruper lacks modifiers, and groups are offered to wards NFZ no longer pays | both | site and app | Warnings are in this branch. The 2027 table waits for NFZ to publish it ([#527](https://github.com/krzysztofbury/minos-health/issues/527)) |
| 2 | 141 of 748 groups cannot be confirmed, such as sepsis, COPD and one coronary stent. They hold about 16% of settled stays | both | site and app | Proposed |
| 3 | No warning about a stay within 14 days of the last one, which NFZ inspections look for | coordinator | site and app | Proposed |
| 4 | Several wards and settlement products need the website, so they fail offline | both | app | Proposed |
| 5 | A result cannot be copied or sent, with the questions a doctor must answer | both | app | Proposed |
| 6 | Catalogues 1b, 1c, 1d and 1ts are not searchable | coordinator | site and app | Proposed |

A public release needs none of rows 2 to 6, but rows 2 and 4 decide whether a
hospital can rely on Gruper offline. Talking to three coders and two doctors
([#38](https://github.com/krzysztofbury/minos-health/issues/38)) should come before
choosing. Reporting to NFZ, corrections and contract tracking stay out: they need
patient data, which Minos does not hold.
