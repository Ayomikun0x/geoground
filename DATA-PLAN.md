# GeoGround — real licensed tile fixture plan (24 Dec 2026)

Status: **plan only. No download, no signup, no spend made or authorised by
this file.** Every acquisition step below is gated on Ayotomiwa's approval.
Companion file: `manifest.example.json` (schema by example, fake hashes).

## 0. What this replaces, and the one-line design

The current sample (`protocol.py`) proves the mechanism on synthetic
rectangles. This plan is how the same protocol runs on real imagery:

> Public tiles teach miners the task. Private held-out tiles — real licensed
> imagery, freshly relabelled by us, labels never published — decide pay.
> A miner is paid only for beating a strong free baseline (HOT fAIr-class
> model, §7) **and** the best public-data lookup, on those hidden tiles.

Three pools, never mixed:

| Pool | Imagery | Labels | Who sees labels | Purpose |
|---|---|---|---|---|
| Public dev | SpaceNet / HOT-OAM | Published source labels | Everyone | Miner training, threshold tuning, demo |
| Held-out scoring | HOT/OpenAerialMap (CC-BY projects) | **Our private relabel** | Validator only | Emissions scoring |
| Canary | Public tile, jitter/flip-transformed | Transformed truth private; public label known | Validator only | Lookup-copy detection (already in `protocol.py`) |

Minimum real fixture for the hackathon demo: **48 public + 64 held-out +
8 canary tiles**. Full target: 200 public / 160 held-out / 24 canary,
rotated so no held-out tile is scored more than 4 rounds before retirement
(§5.6). One scoring round = 32 tiles (24 held-out + 4 canary + 4 hard
negatives drawn from held-out pool, §6).

Tile spec (v1, buildings only — roads are a later task, never mixed into
the same score): 512×512 px, GSD 0.30–0.50 m (tile ≈ 150–255 m across),
RGB GeoTIFF/PNG, north-up or lossless 90°-rotation/flip transform (§5.3),
miner returns GeoJSON polygons in tile pixel coordinates; validator
rasterises at native resolution and scores pixel IoU + F1 exactly as
`protocol.py` does, plus instance-F1 @ IoU 0.50 as a reported (not yet
paid) metric. Boundary tolerance: none in v1 scoring, but report F1 with a
2 px tolerance band alongside, because 0.3–0.5 m GSD + roof-vs-footprint
offset makes sub-2px boundary disputes noise, not skill.

## 1. Sources and licences (verified 24 Dec 2026, re-verify at download)

Not legal advice. The rule that keeps us safe: **licence and attribution are
recorded per layer (imagery / labels / prior) in the manifest, layers are
stored as separate files, and we never publish a merged derivative database
mixing share-alike sources.** Private validator-only use and public
distribution are different acts; several obligations below trigger only on
distribution — but tiles *are* distributed to miners, so assume distribution
for anything in the miner payload.

### 1.1 SpaceNet (buildings: SN2; roads later: SN3/SN5) — CC BY-SA 4.0
- What: 0.3 m WorldView imagery + building footprints, several cities;
  distributed via AWS Open Data / spacenet.ai. Licence CC BY-SA 4.0.
- Role in GeoGround: **public dev pool + baseline training + canary source
  only.** Its labels are public, so a SpaceNet tile can never be a fair
  held-out tile — lookup would score near-perfectly. Relabelling it does
  not fix that; the public label is already a strong answer.
- Obligations: attribution ("The SpaceNet Dataset by SpaceNet Partners,
  CC BY-SA 4.0" + Maxar imagery credit per release notes); adapted material
  we distribute (cropped/rotated tiles, derived label sets) must be offered
  under CC BY-SA 4.0. That is acceptable for the public pool — it is meant
  to be shared. It is one more reason SpaceNet stays out of the private
  pool: we do not want share-alike arguments anywhere near held-out truth.
- Acquisition (gated): small subset only (one AOI, ≤200 tiles, <1 GB) from
  the public S3 bucket; record bucket/key + SHA-256 per file in manifest;
  verify anonymous access works before assuming no AWS account is needed.

### 1.2 HOT / OpenAerialMap imagery — CC BY 4.0 per project (verify each)
- What: drone/aerial imagery hosted by the Humanitarian OpenStreetMap Team
  (HOT) via OpenAerialMap (OAM), typically 0.05–0.5 m GSD, strong coverage
  of exactly the informal-settlement / disaster-mapping geographies where
  building extraction is worth paying for. The HOTOSM Buildings dataset
  pairs OAM imagery (CC BY 4.0, attribution to Open Imagery Network
  contributors) with OSM labels (ODbL, §1.4) — imagery and labels carry
  *different* licences; the manifest must too.
- Role: **the held-out imagery source.** The imagery itself being public is
  fine — miners receive the tile anyway. What must stay private is the
  label, and ours is created de novo (§5), so there is nothing to look up.
  Prefer recent OAM projects whose imagery post-dates local OSM/Google
  coverage: new construction since the last public label is free,
  naturally-occurring hard positives.
- Obligations: CC BY 4.0 attribution per project (photographer/org named in
  OAM metadata — copy verbatim into manifest `attribution`); indicate
  changes (crop/rotate/resample). **Verify the licence on each OAM project
  page before use** — OAM is a host, not a single licence; skip any project
  not explicitly CC BY (or CC0). No share-alike, so our private labels over
  CC BY imagery stay private. This is the cleanest held-out combination.
- Acquisition (gated): OAM STAC/catalogue lookup, download only the AOIs in
  the manifest; record project id, capture date, GSD, licence URL.

### 1.3 Google Open Buildings v3 — CC BY 4.0 *or* ODbL 1.0 (our election)
- What: 1.8 B model-detected building polygons, Africa / South & SE Asia /
  Latin America, inference May 2023, per-polygon confidence. Dual-licensed:
  CC BY 4.0 or ODbL 1.0 at the user's choice.
- Role: **weak prior and hard-negative miner — never ground truth.** It is
  model output with a 2023 vintage: it splits compounds into fragments,
  misses post-2023 construction, and its errors are exactly what a good
  miner should beat. Uses: (a) disagreement mining — Google says building /
  imagery says none (and vice versa) → candidate hard tiles; (b) a
  "public lookup" score per tile (§7.4): copying Google must not pay.
- Obligations: **elect CC BY 4.0** (attribution only, no share-alike) and
  record `licence_election: "CC-BY-4.0"` in the manifest so the choice is
  auditable. Attribution: "Google Open Buildings v3, CC BY 4.0".
- Acquisition (gated): one country file via HDX or one S2-cell CSV — never
  the 178 GB full set. Nigeria file first if AOIs are Nigerian.

### 1.4 OpenStreetMap — ODbL 1.0
- What: human-mapped building polygons, live, completeness varies wildly.
- Role: (a) **public label for canary tiles** (the copy a cheat returns);
  (b) completeness check when choosing held-out AOIs (sparse OSM = lookup
  is weak = fair tile); (c) demolished-building hard negatives (OSM says
  building, current imagery says empty).
- Obligations: attribution "© OpenStreetMap contributors, ODbL 1.0".
  ODbL share-alike: a *derivative database* we publicly use must be offered
  under ODbL; a *produced work* (e.g. published aggregate scores, a demo
  map image) needs attribution/notice, not the underlying database.
  Consequences for us: keep OSM extracts in their own files, never merge
  OSM polygons into our private truth files, never publish the held-out
  label set (it is ours, but if it were ever OSM-derived, publishing would
  trigger share-alike and destroy the held-out property anyway). Scoring
  privately inside the validator is not public distribution.
- Acquisition (gated): small Overpass extracts per AOI, timestamped —
  the extract date matters, because "what a cheat could look up" is
  defined at round time, not at plan time.

### 1.5 Explicitly excluded sources
- Sentinel-2 (10 m): too coarse for building outlines. Context/change
  signal only, never a scoring tile.
- xView2/xBD (CC BY-NC-SA), Maxar Open Data (CC BY-NC): non-commercial
  terms are incompatible with an emissions-paying subnet. Excluded.
- Google/Microsoft/Bing basemap tiles: no licence to redistribute as
  miner payloads. Excluded, no scraping.
- Any OAM project, SpaceNet release, or fAIr base model whose licence we
  have not read on its own page. "Probably open" = excluded until read.

### 1.6 Attribution bundle
Ship `NOTICE.md` with the repo/demo listing every source used, licence,
attribution string, and "changes made" (crop/rotate/resample/relabel).
Miner payload metadata carries the imagery attribution for that tile.
Demo dashboard footer carries the same bundle. Attribution is part of the
fixture, not an afterthought — a tile without an attribution string fails
manifest validation (§4).

## 2. AOI selection (where held-out tiles come from)

Pick AOIs a buyer would care about and where lookup is weak:

1. **Nigeria / West Africa first** (founder domain, Google coverage exists
   for prior-mining, OSM completeness patchy): e.g. peri-urban Lagos
   fringe, Ibadan, Kano outskirts — final AOIs only after checking OAM
   project availability + capture dates; do not name an AOI in the demo
   until its imagery licence is verified.
2. Stratify by settlement type (§6 quotas): dense informal, formal
   residential, industrial/warehouse, rural scattered, market/commercial.
3. Freshness rule: imagery capture date **after** the newest public label
   for that ground (OSM last-edit / Google May-2023 inference) wherever
   possible; record both dates in the manifest (`imagery_date`,
   `public_label_date`) and the gap. A tile whose public label is newer
   than the imagery is a canary candidate, not a held-out tile.
4. Geographic split discipline: public and held-out AOIs are disjoint with
   ≥500 m buffer; never split one neighbourhood randomly tile-by-tile
   (adjacent tiles leak roof style, label habits, and lookup value).
5. Privacy/safety: building outlines only, no people/vehicle identification
   task, no sensitive-site AOIs (military, etc.). 0.3–0.5 m GSD does not
   identify individuals; keep it that way.

## 3. Fixture layout on disk (validator machine only for private parts)

```
geoground/data/
  NOTICE.md                  # attribution bundle (§1.6)
  manifest.json              # full manifest incl. private fields — NEVER shipped to miners
  public/    tiles/*.png  labels/*.geojson     # shareable (CC BY-SA / CC BY as recorded)
  heldout/   tiles/*.png  labels/*.geojson     # labels validator-only, encrypted at rest
  canary/    tiles/*.png  labels/*.geojson  public_labels/*.geojson
  priors/    google/*.geojson  osm/*.geojson   # per-AOI extracts, own licences, unmerged
  baseline/  model card, weights hash, threshold, public-dev scores
```

Miner payload per round is a projection of the manifest (§4.2): tile image
+ `tile_id`, `gsd_m`, imagery attribution. Nothing else. In particular no
coordinates, no AOI name, no source project id — coordinates are a lookup
key, so they never leave the validator.

## 4. Tile manifest schema

One JSON document, `manifest_version` semver. Per-tile record fields
(example in `manifest.example.json`):

| Field | Meaning |
|---|---|
| `tile_id` | Opaque id (`gg-<pool>-<hash8>`); encodes nothing geographic |
| `pool` | `public` \| `heldout` \| `canary` |
| `split` | `dev` \| `score` \| `retired` |
| `imagery.source` / `.project_id` / `.capture_date` / `.gsd_m` / `.size_px` | Provenance of the pixels |
| `imagery.licence` / `.attribution` / `.licence_url` | Per-layer licence (§1) |
| `imagery.sha256` | Hash of the exact tile file miners receive |
| `transform` | `none` \| `rot90` \| `rot180` \| `rot270` \| `flip_h` \| `flip_v` applied to imagery+truth together, validator-only |
| `truth.kind` | `source_label` (public) \| `private_relabel` \| `canary_transformed` |
| `truth.sha256_commitment` | SHA-256 of canonical truth GeoJSON + per-round salt, published before the round (extends `Tile.commitment()` in `protocol.py`) |
| `truth.annotators` / `.agreement_iou` / `.adjudicated` | Relabel QA (§5.4) |
| `prior.google_f1` / `prior.osm_f1` | Public-lookup scores vs truth, validator-only (§7.4) |
| `baseline.f1` / `baseline.model_hash` | Frozen baseline score on this tile (§7) |
| `stratum` | Settlement/hard-negative class (§6) |
| `exposure.rounds_used` / `.max_rounds` / `.retired_reason` | Leakage budget (§5.6) |
| `geo` | Validator-only: CRS, bbox, AOI id. **Never in miner payload** |

### 4.1 Validation rules (a manifest that fails these does not run)
- Every tile has licence + attribution for imagery, and for labels if
  source-labelled. No licence string → tile rejected.
- Held-out tiles: `truth.kind == private_relabel`, imagery licence CC BY
  or CC0, `geo` present in private manifest and absent from miner payload.
- Canary tiles: public label present, transform ≠ `none` or jitter applied.
- Commitments recomputed and matched before each round; salt revealed only
  when the tile retires, so anyone can then verify truth was never moved.

### 4.2 Miner-view projection (the only thing miners ever receive)
`{tile_id, image, gsd_m, imagery_attribution, task: "buildings"}`.
Unit-test this projection the way `protocol.py` tests `miner_view()`:
assert no `geo`, no truth, no prior, no stratum, no pool name leaks.
Pool must be invisible — a miner who can tell canary from held-out can
behave honestly only on canaries.

## 5. Held-out relabel workflow

The private label is the product. Treat it like surveying control: known
provenance, checked twice, hash-committed before use.

1. **Acquire (gated).** Download the approved OAM AOI imagery + Google/OSM
   priors for the same ground. Record hashes/dates/licences immediately.
2. **Tile.** Cut 512×512 tiles at native GSD (resample only if GSD outside
   0.30–0.50 m; record resampling in `transform`/changes note). Discard
   tiles >20% cloud/shadow-obscured or >10% no-data.
3. **De-identify.** Assign opaque `tile_id`, strip EXIF/georeference from
   the miner copy, apply a random lossless transform (90° rotations/flips)
   to imagery and truth together. Buildings have no canonical orientation,
   so this costs the miner nothing and breaks naive coordinate/pixel
   matching against the public source. Keep the transform + geo only in
   the private manifest.
4. **Double annotation, blind.** Two independent digitisations of every
   held-out tile (QGIS or JOSM, offline, imagery only — annotators do not
   see Google/OSM priors, or the "private" label becomes a copy of the
   public one). Labelling rules, written before starting:
   - Outline = roof outline as visible (state it; footprint-vs-roof offset
     is the classic surveyor trap — consistency beats philosophy).
   - Minimum mapping unit 10 m²; smaller structures ignored by everyone,
     including baseline post-processing.
   - Merged terraces/compound roofs: split where a roof break/ridge line is
     visible, else one polygon — rule applied identically in adjudication.
   - Under-construction (walls, no roof): label if footprint is unambiguous,
     flag `construction: true`; tents/tarpaulins/market stalls: **not**
     buildings (they are hard negatives, §6).
   - Tree-occluded buildings: label visible part only; >50% occluded →
     mark tile region `ignore` and exclude from scoring mask.
5. **Adjudication + agreement gate.** Compute inter-annotator pixel IoU per
   tile. Target median ≥0.90; any tile <0.85 is adjudicated by the
   surveyor (Ayotomiwa) against the written rules, and the disagreement
   cause logged (roof edge / merged split / occlusion / missed building).
   Tiles still ambiguous after adjudication are dropped, not forced —
   a noisy truth tile pays miners for guessing our noise. Seed each
   annotation batch with 2 already-adjudicated gold tiles to catch drift.
6. **Commit, expose, retire.** Hash-commit truth+salt before first use.
   Exposure budget: max 4 scoring rounds per tile, then retire to public
   pool (publish truth + salt; the reveal proves the commitment and grows
   the public set — retirement is a feature, it is how the dataset
   compounds). Retire immediately on any suspected leak. Per-miner tile
   order is shuffled; optional per-miner 8 px crop offset (scored on the
   intersection) as a leak-tracing watermark if miner count grows.
7. **Throughput honesty.** Double annotation is the bottleneck: budget
   ~10–20 min/tile/annotator at 512² dense informal. 64 held-out tiles ≈
   25–40 annotator-hours. That is the real cost of "real data" — plan the
   hackathon fixture at 64, not 500, and say so in the demo. (AI-assisted
   pre-labelling with the baseline model + human correction is allowed
   **only** if the corrector is blind to priors and every polygon is
   human-verified; record `truth.assisted: true`. Uncorrected model output
   as truth would make the baseline unbeatable by construction — banned.)

## 6. Hard negatives and stratification

A round of easy formal-residential tiles pays for a mediocre model. Quotas
for the held-out pool (and mirrored, roughly, in public dev so miners can
train for what is scored):

| Stratum | Share | Why it is hard / what it catches |
|---|---|---|
| Dense informal settlement | 25% | Touching roofs, tiny units, tarpaulin vs metal roof |
| Formal residential | 15% | The easy control group; baseline should do well |
| Industrial / warehouse | 10% | Huge roofs, roof furniture, containers beside buildings |
| Rural scattered | 10% | Sparse positives, long shadows, trees |
| Market / commercial dense | 10% | Stalls and awnings that are not buildings |
| **Hard-negative dominant** | 20% | See taxonomy below; catches FP-happy miners |
| Change tiles (post-prior construction/demolition) | 10% | Lookup is stale; only reading the imagery pays |

Hard-negative taxonomy (mine candidates via prior/baseline disagreement,
then verify by relabel — a hard negative is only hard if truth says empty):
solar-panel arrays, shipping containers, parked vehicles/trucks, swimming
pools, bare-earth/rock slabs, concrete yards & parking lots, road
intersections, bridges, greenhouses, tents/tarpaulins, market stalls,
tree-canopy blobs, building-shaped shadows, construction sites without
roofs, demolished plots (OSM/Google still show a building).
Rules: ≥15% of scored tiles have <2% building cover (empty-tile F1 defined
as 1.0 only if prediction is also ~empty — already the `protocol.py`
convention; keep it and state it to miners); every stratum appears in
every round (stratified draw, not pure random), so round-to-round scores
are comparable; baseline F1 is reported per stratum on public dev so
miners see where the bar is beatable.

## 7. Strong baseline plan — HOT fAIr (with a licence correction)

**Correction to README/GATES-DRAFT:** fAIr the platform is **AGPL-3.0**,
not Apache-2.0 (verified on the hotosm/fAIr repo, 24 Dec 2026). Base
models live in a separate fAIr-models repo with per-model licences
(imagery/label/model licences listed on fAIr's Licensing page). The plan
below never embeds AGPL code into the subnet codebase without a deliberate
decision; it uses fAIr as the *reference for what "strong free baseline"
means*, in one of three gated options:

- **Option A (preferred): fAIr base-model weights, inference only.**
  Pick a published fAIr base building-segmentation model whose own licence
  permits our use (read it on the model card; RAMP/Eff-UNet lineage is the
  classic fAIr building model). Run it as a frozen validator-side process.
  No fAIr platform code in our repo → no AGPL entanglement; model licence
  + training-data attribution recorded in `baseline/` model card.
- **Option B: train our own Eff-UNet/RAMP-style baseline** on public pool
  only (SpaceNet CC BY-SA + HOTOSM Buildings), publish weights + training
  recipe. More work, cleanest licence story, and "we trained the baseline
  miners must beat" is a strong demo line. Share-alike note: weights
  trained on CC BY-SA data — publish them openly and attribute; do not
  claim proprietary rights over them.
- **Option C: run fAIr itself (AGPL) as a separate service.** Only if we
  consciously accept AGPL obligations for that component (source offer to
  network users). Not needed for the hackathon; listed so nobody drifts
  into it by accident.

Whichever option, the baseline must be *strong but beatable*, and frozen:
1. **Freeze** model hash, threshold, post-processing (polygonise, simplify
   tolerance ≈1 px, min area 10 m² — same rules as truth §5.4) in the
   manifest. Any change = new baseline version, announced, scores not
   compared across versions.
2. **Tune on public dev only** (threshold, TTA on/off). Never tune on
   held-out; held-out baseline F1 is measured, not optimised.
3. **Publish public-dev baseline scores per stratum** so miners know the
   bar before spending compute. A baseline nobody can beat kills the
   market; a baseline everybody beats pays for noise. Target: strong
   public-dev F1 (expect roughly 0.80–0.90 pixel-F1 on formal, lower on
   informal — measure, do not promise), with visible headroom on informal
   + change strata where local fine-tuning wins. That headroom *is* the
   subnet's value proposition.
4. **Pay bar = max(baseline, public lookup).** Per tile, compute Google
   and OSM polygon F1 vs private truth (`prior.*_f1`). Round pay uses
   `max(0, miner_F1 − max(baseline_F1, google_F1, osm_F1))²`, extending
   the current `max(0, miner − baseline)²`. Copying any public source then
   pays zero even on tiles where the model baseline is weak, and canaries
   (§0) catch the copy attempt itself. This is the single most important
   upgrade from synthetic to real data.
5. **Determinism + budget:** fixed seed, CPU-runnable inference for
   32 tiles/round within validator round time (measure on the HP laptop;
   if GPU is needed, that is a stated gate, not an assumption). Baseline
   predictions per round are hash-committed alongside truth commitments.
6. **Clone test:** a miner returning baseline output verbatim must score
   share 0 — already proven in the synthetic sample; re-prove on the real
   fixture as an acceptance test (§8).

## 8. Acceptance tests for the real fixture

1. Manifest validates (§4.1); every tile licence/attribution present.
2. Miner-view projection leak test passes (§4.2).
3. Baseline-clone miner → share 0; Google-copy miner → share 0;
   OSM-copy miner → share 0 (or canary-zeroed); a fine-tuned/strong miner
   → share > 0. Same four-actor demo as the synthetic round, on real tiles.
4. Inter-annotator median IoU ≥0.90 on held-out; adjudication log exists.
5. Commitments verify after a retirement reveal.
6. Round runs end-to-end on the laptop in stated time, no cloud, no spend.

## 9. Sequence to 18 Jan 2027 (internal deadline; all steps gated)

1. **Now–28 Dec:** approve this plan + AOI shortlist; verify OAM project
   licences and fAIr base-model licence on their own pages (reading only,
   no download/signup). Kill criteria in GATES-DRAFT still apply.
2. **29 Dec–3 Jan:** acquire public pool (SpaceNet subset) + priors;
   baseline Option A/B decision; baseline v1 + public-dev scores.
3. **4–10 Jan:** held-out AOI imagery acquired; double annotation sprint
   (64 tiles); adjudication; manifest v1 frozen + committed.
4. **11–15 Jan:** real-fixture rounds, four-actor acceptance demo (§8),
   dashboard on real tiles with attribution footer.
5. **16–18 Jan:** audit (licences, leaks, commitments), submit.
   If annotation slips, ship fewer held-out tiles honestly labelled —
   never backfill truth with uncorrected model output (§5.7).

## 10. Risks stated plainly

- **Licence drift:** project/model licences change; re-verify at download
  and record the licence URL + date accessed in the manifest.
- **Lookup gets better:** OSM/Google improve; freshness rule (§2.3) +
  retirement (§5.6) + pay-bar max (§7.4) are the countermeasures, and they
  need the annotation pipeline to keep running — that ongoing relabel work
  is the subnet's real operating cost, and its moat.
- **Annotation cost** is human hours, not compute (§5.7). Budget it or the
  held-out pool starves.
- **AGPL drift:** nobody copies fAIr platform code into the repo "just for
  the demo" without the Option C decision (§7).
