# NOTICE — attribution and third-party licences

GeoGround code in this repository is MIT-licensed (see `LICENSE`).
No third-party code, model weights, imagery or labels are vendored
in this repository. The demo video (hosted separately, not in this
repo) shows one public development tile:

- SpaceNet Buildings v2, AOI_2_Vegas img1015 (Maxar/DigitalGlobe
  imagery), via a Hugging Face smoke-test sample. Licence:
  CC BY-SA 4.0. Attribution: "The SpaceNet Dataset by SpaceNet
  Partners, CC BY-SA 4.0; imagery Maxar." Changes: 16-bit to 8-bit
  normalise/stretch, crop/zoom, outlines drawn from source GeoJSON.
  Public dev tile only — never held-out scoring truth.

Planned data sources (not yet downloaded into this repo; each must be
re-verified at download and recorded per tile in the manifest, see
`DATA-PLAN.md` and `manifest.example.json`):

- SpaceNet (buildings) — CC BY-SA 4.0, Maxar imagery credit.
- HOT / OpenAerialMap imagery — CC BY 4.0 per project, verified
  project by project; non-CC-BY projects are skipped.
- Google Open Buildings v3 — CC BY 4.0 election recorded in manifest.
- OpenStreetMap — ODbL 1.0, "© OpenStreetMap contributors".
- HOT fAIr baseline platform — AGPL-3.0 (platform); any base model
  needs its own per-model licence check before use. No fAIr code or
  weights are included here; the shipped baseline is original
  standard-library morphology code.

Held-out ground-truth labels are private validator data and are
never published in this repository.
