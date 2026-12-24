# Attribution bundle — GeoGround real-tile fixture

Acquired 2026-12-24, anonymously, no signup, no spend. Per-tile licence,
attribution, source URL and SHA-256 (raw source + shipped crop) are in
`manifest.json`. This file is the human-readable bundle
(DATA-PLAN.md §1.6).

## SpaceNet 2, AOI_2_Vegas (public-dev + canary tiles)

- Licence: **CC BY-SA 4.0** —
  https://creativecommons.org/licenses/by-sa/4.0/
- Attribution: The SpaceNet Dataset by SpaceNet Partners, CC BY-SA 4.0
  (Maxar/DigitalGlobe WorldView-3 imagery, AOI_2_Vegas; capture
  2015-10-22 per spacenet.ai AOI page).
- Source: public AWS bucket `spacenet-dataset`, keys under
  `spacenet/SN2_buildings/train/AOI_2_Vegas/{PS-RGB,geojson_buildings}/`
  (exact URLs in manifest). Anonymous HTTPS GET worked; no AWS account.
- Changes made: centre crop 650→512 px, 16-bit→8-bit per-channel
  2–98 percentile stretch, PNG; labels converted lon/lat → crop pixel
  coordinates, source properties stripped; canary copies additionally
  flip_h on imagery+truth together.
- Share-alike: these adapted tiles/labels are distributed under
  CC BY-SA 4.0, same as the source. They are public-dev/canary only —
  never held-out truth, because the labels are published.

## HOT / OpenAerialMap (one unlabelled held-out candidate tile)

- Licence: **CC BY 4.0** — https://creativecommons.org/licenses/by/4.0/
  (verified per-item in the STAC catalog record, not assumed from the
  host: a neighbouring Lagos mosaic item in the same catalog is
  CC-BY-NC-4.0 and was rejected for that reason.)
- Attribution: Arpenture Consultants Limited via HOT OpenAerialMap /
  Open Imagery Network contributors, CC BY 4.0. (Provider contact
  email in the STAC metadata deliberately not republished.)
- Source: STAC item `[validator-only, redacted in public repo]` via
  https://api.imagery.hotosm.org/stac/search (Lagos-area bbox query),
  asset COG on `oin-hotosm-prod.s3.amazonaws.com`; GSD 0.25 m,
  captured 2021-10-17/18, DJI Phantom 4 V2.0.
- Changes made: 512×512 crop from the COG, PNG.
- **No label exists for this tile and none is published.** It must not
  be published with its location before private annotation, or it is
  burned as a held-out tile (reverse lookup). See `REAL-TILES.md`.
  `heldout_candidate/` is git-ignored for this reason.

## Not used

Google Open Buildings / OSM priors: not downloaded for this fixture
(no prior F1 computed yet). xView2/xBD and Maxar Open Data remain
excluded (non-commercial terms, DATA-PLAN.md §1.5).

Public repo note: tile images, full manifest and acquisition script are
validator-side; public SpaceNet tiles are reproducible from the sources
above. Held-out candidate identifiers are redacted here by design.
