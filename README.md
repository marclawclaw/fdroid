# marclawclaw unofficial builds: F-Droid repository

> [!WARNING]
> **These are unofficial builds. They are not affiliated with, endorsed by or supported by Rabby/DeBank,
> Core Devices/Pebble or FUTO in any manner.** Do not send bug reports about them to those projects;
> use the issue tracker of the fork instead. For official builds, use each project's own channels.

One F-Droid repository for the unofficial, CI-built Android APKs published by the `marclawclaw` forks.
Add it once to [F-Droid](https://f-droid.org/), [Droid-ify](https://github.com/Droid-ify/client) or
[Neo Store](https://github.com/NeoApplications/Neo-Store) and get updates for all of them.

| App | What it is | Package | Licence | Fork |
|---|---|---|---|---|
| Bunnit | Unofficial rebuild of [Rabby Wallet](https://github.com/RabbyHub/rabby-mobile) (renamed, as Rabby's licence asks) | `io.github.marclawclaw.bunnit` | MIT | [marclawclaw/bunnit](https://github.com/marclawclaw/bunnit) |
| Caillou | Unofficial rebuild of the [Pebble app](https://github.com/coredevices/mobileapp) (renamed, as Core Devices asks) | `io.github.marclawclaw.caillou` | GPL-3.0-only | [marclawclaw/caillou](https://github.com/marclawclaw/caillou) |
| FUTO Keyboard | Unmodified unofficial build of [FUTO Keyboard](https://github.com/futo-org/android-keyboard) | `org.futo.inputmethod.latin` | FUTO Source First License 1.1 (source-available, **not free software**) | [marclawclaw/android-keyboard](https://github.com/marclawclaw/android-keyboard) |

Read each fork's README before installing: for example FUTO Keyboard and Caillou cannot be installed next to
(or update) the official apps, while Bunnit installs side by side with Rabby.

## Add the repository

**Repository URL:** `https://marclawclaw.github.io/fdroid/repo`

**Fingerprint (SHA-256 of the index signing certificate):**

```
7BD1E6660AB169DAB73CFF1DE399082892839DB929D1EC93E689876D57AF3043
```

On your phone, open the **Add to F-Droid** button on <https://marclawclaw.github.io/fdroid/>, or this link
(F-Droid offers to open it):
[`https://marclawclaw.github.io/fdroid/repo?fingerprint=7BD1…3043`](https://marclawclaw.github.io/fdroid/repo?fingerprint=7BD1E6660AB169DAB73CFF1DE399082892839DB929D1EC93E689876D57AF3043).
The direct client link is
`fdroidrepos://marclawclaw.github.io/fdroid/repo?fingerprint=7BD1E6660AB169DAB73CFF1DE399082892839DB929D1EC93E689876D57AF3043`.
Or scan this QR code with your F-Droid client:

<img src="assets/add-repo-qr.png" width="240" alt="QR code: https://marclawclaw.github.io/fdroid/repo?fingerprint=7BD1E6660AB169DAB73CFF1DE399082892839DB929D1EC93E689876D57AF3043">

Adding the repository with the fingerprint makes the client refuse any index not signed by this key.

## How it works

[`.github/workflows/publish.yml`](.github/workflows/publish.yml) runs every hour (stopping early when no fork has a new release), on every push to `main` and on demand:

1. [`scripts/collect.py`](scripts/collect.py) reads [`apps.json`](apps.json) and lists each fork's GitHub releases
   (drafts and pre-releases skipped). For up to three recent releases per app it downloads the APK and accepts it
   only if
   - its SHA-256 matches the release's `.sha256` asset,
   - `apksigner verify` passes and the APK has exactly one signer, the certificate pinned in `apps.json`:

     | App | Signing certificate SHA-256 |
     |---|---|
     | Bunnit | `955f7b6926903eb814b564debe3102ce71a970cb3b8b8752c7d871075c74d2bb` |
     | Caillou | `d9210b43cc4ebfab1b5361c282e8e33af48cb7aad010bc6193baeaea19e0cc9a` |
     | FUTO Keyboard | `043c6bbf003c2765ac90b7843e47c90cc4b5cac5aca2c40fd350b8ae75091365` |

   - its package name is the pinned one, and
   - `gh attestation verify --repo <fork>` confirms the fork's own workflow built it.

   Anything else fails the run; nothing is published. An app without a usable release yet is skipped.
2. `fdroid update` ([fdroidserver](https://gitlab.com/fdroid/fdroidserver), installed hash-pinned from
   [`requirements.txt`](requirements.txt)) builds the index from those APKs and [`metadata/`](metadata), and signs
   it with the repository key, which lives only in the `release` environment's secrets (`FDROID_KEYSTORE_B64`,
   `FDROID_KEYSTORE_PASS`; that environment only accepts the `main` branch).
3. [`scripts/check_site.py`](scripts/check_site.py) checks that the index is signed by the fingerprint above, matches
   the APKs on disk, and lists only pinned packages and signers; then the site is deployed to GitHub Pages.

The scheduled run skips the build when the live index already serves exactly the selected APKs.

The APKs' own signing keys are the forks' keys; this repository never re-signs an APK. Its key only signs the index.

### Hosting and history

The repository is a static site on GitHub Pages, deployed from a workflow artifact, so the APKs never enter git
(git refuses files over 100 MB, and the Bunnit APK alone is about 280 MB). Each run rebuilds the repository from the
forks' releases, so no state is kept between runs.

GitHub Pages sites may be at most 1 GB, so older versions are kept only while they fit: the newest release of every
app always goes in, then older releases (up to three per app) newest first, smallest first, while the APKs total
under 950 MB. In practice that is the current version of each app plus one or two older ones. The forks' GitHub
releases keep every version. The site also has a soft bandwidth limit of 100 GB a month.

## Maintenance

- **Add an app:** add it to `apps.json` (package, fork, asset pattern, pinned signer) and add `metadata/<package>.yml`.
- **Update fdroidserver:** edit `requirements.in` and regenerate the lock with Python 3.12:
  `pip-compile --generate-hashes --allow-unsafe --strip-extras -o requirements.txt requirements.in`.
- **Index signing key:** a 4096-bit RSA key in a PKCS#12 keystore (alias `repokey`). If it is ever replaced, every
  user has to remove and re-add the repository, and `REPO_FINGERPRINT` in the workflow and this README must change.
