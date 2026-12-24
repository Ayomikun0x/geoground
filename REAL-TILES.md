# GeoGround — real licensed tile fixture (built 24 Dec 2026)

This replaces "real tiles are planned" with a small real fixture, and
states plainly what it does **not** yet prove. Plan: `DATA-PLAN.md`.
Code: `real_tiles.py` (projection, baseline, scoring),
`data/build_fixture.py` (acquisition + build, reproducible).
Data: `data/` — `manifest.json`, `results.json`, `NOTICE.md`, tiles and
labels. Tests: `tests/test_real_tiles.py` (6 tests, all passing;
needs numpy/Pillow/scipy, unlike the stdlib-only protocol tests).

## What was acquired (anonymous, no signup, no spend)

1. **SpaceNet 2 public-dev tiles (CC BY-SA 4.0).** Four AOI_2_Vegas
   PS-RGB tiles (img3, img10, img1002, img1015) plus their building
   GeoJSON, downloaded by anonymous HTTPS GET from the public AWS
   bucket `spacenet-dataset` — no AWS account was needed, contrary to
   the older spacenet.ai wording. Each tile is centre-cropped
   650→512 px, stretched 16-bit→8-bit per channel, and its label is
   converted from lon/lat to crop pixel coordinates with source
   properties stripped. img1002 contains **zero buildings** (highway /
   bare earth): a real hard negative, kept on purpose.
2. **Canary tiles.** flip_h copies of img10 and img1015, imagery and
   truth flipped together, public label left unflipped — the lookup
   signature from `protocol.py`, now on real imagery.
3. **One HOT/OpenAerialMap held-out candidate tile (CC BY 4.0).**
   Found through the public STAC catalog
   (`api.imagery.hotosm.org/stac/search`, Lagos-area bbox): item
   `[validator-only, redacted in public repo]`, producer Arpenture Consultants Limited,
   DJI Phantom 4, captured 2021-10-17/18, GSD 0.25 m, licence
   CC-BY-4.0 **verified on the item record**. A neighbouring Lagos
   mosaic item in the same catalog is CC-BY-NC-4.0 and was rejected —
   per-item licence checking is not optional. A 512×512 crop is stored
   under `data/heldout_candidate/` (git-ignored, validator-only).

Tile IDs are opaque hashes (`gg-<hash8>`): an earlier draft encoded
source and image number in the ID, the miner-view leak test caught it,
and it was fixed before anything shipped. Per-tile licence,
attribution, source URL, capture date, GSD and SHA-256 of both the raw
source file and the shipped crop are in `data/manifest.json`;
`data/NOTICE.md` is the human attribution bundle. Adapted SpaceNet
material is distributed under CC BY-SA 4.0, as share-alike requires.

## What is NOT here (the honest blocker)

- **No scored held-out tile exists yet.** The OAM tile is real CC-BY
  imagery with **no label**. Scoring needs private truth: two blind
  annotators plus adjudication per DATA-PLAN.md §5 (~10–20 min/tile/
  annotator). That is human time, not a download, and it has not been
  done. No held-out label is published anywhere in this fixture, and
  the candidate tile must not be published with its location before
  annotation or it is burned by reverse lookup.
- **SpaceNet can never fill that gap.** Its labels are published, so
  returning the public label scores F1 1.0 on public tiles by
  construction. Public tiles teach and tune; they cannot decide pay.
- **The baseline is weak.** It is brightness + morphology (mean RGB
  > 120 after stretch, 3×3 closing/opening, drop components < 111 px
  = 10 m² at 0.30 m GSD), threshold swept 100–180 on these same public
  tiles (best 120; overfit caveat). It is a placeholder for the
  fAIr-class strong baseline in DATA-PLAN.md §7, not a substitute.
  On the empty img1002 tile it hallucinates buildings and scores
  F1 0.0 — exactly the failure a strong baseline must not have.
- **The strong miner is simulated** (truth shifted 1 px, eroded 1 px).
  It proves pay mechanics on real tiles, not extraction skill.
- Google/OSM prior F1 (the `max(baseline, lookup)` pay bar) is not
  computed yet; no prior data was downloaded for this fixture.
- These demo canaries are mapped to their source tiles in the
  manifest for auditability, so they are burned for real scoring.
  Production canaries must stay unmapped and opaque.

## Measured round (6 scored tiles: 4 public + 2 canary; OAM unscored)

Baseline per tile (F1 / IoU): img3 0.6263/0.4560, img10 0.8071/0.6766,
img10-canary 0.8074/0.6770, img1002-empty 0.0000/0.0000,
img1015 0.6790/0.5140, img1015-canary 0.6789/0.5138.
Mean baseline F1 **0.5998**, IoU 0.4729. Label alignment was checked
visually (truth overlay on imagery) before scoring.

| Actor | Mean F1 | Mean IoU | Canary copy? | Emission share |
|---|---|---|---|---|
| Baseline clone | 0.5998 | 0.4729 | no | **0** |
| Simulated strong (perturbed truth) | 0.9573 | 0.9188 | no | **1.0** |
| Lookup cheat (public label on canaries) | 0.7251 | 0.6653 | **yes** | **0** |

Reward = `max(0, miner F1 − baseline F1)²`, zeroed on canary copy —
same rule as the synthetic round, now measured on real imagery.
Full per-tile numbers: `data/results.json`.

## Miner-view leak test

Miners receive exactly `{tile_id, image, gsd_m, imagery_attribution,
task}`. `validate_manifest()` asserts per tile: licence+attribution
present, hashes present, pool/truth-kind rules, held-out-candidate
imagery is CC-BY/CC0 with no truth claimed, and the miner view
contains no pool, geo, bbox, project id, transform, truth or source
strings. The test suite also verifies every shipped file's SHA-256
against the manifest.

## Reproduce

```bash
python3 data/build_fixture.py        # downloads ~13 MB raw to /tmp cache
python3 tests/test_real_tiles.py     # 6 tests
python3 real_tiles.py                # manifest check + round as JSON
```

Raw downloads are cached outside the fixture and not shipped; the
fixture itself is ~4 MB. Next steps, in order: (1) privately annotate
the OAM candidate plus more CC-BY AOIs to the DATA-PLAN quotas,
(2) replace the placeholder baseline with a licensed fAIr-class model
or our own trained baseline, (3) add Google/OSM prior F1 to the pay
bar. Until (1) lands, every number here is public-dev evidence only.
