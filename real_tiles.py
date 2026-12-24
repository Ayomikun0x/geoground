"""GeoGround real-tile fixture: miner-view projection, weak morphology
baseline, and a scoring round on real licensed imagery.

Honesty labels (see REAL-TILES.md):
- SpaceNet tiles are PUBLIC DEV only. Their labels are published, so a
  lookup scores F1 1.0 on them; they can never be held-out scoring tiles.
- The HOT/OpenAerialMap tile is an UNLABELLED held-out *candidate*: real
  CC-BY imagery with no truth yet. It is not scored. Held-out scoring
  still needs private double annotation (DATA-PLAN.md section 5).
- The "strong miner" here is SIMULATED: source truth perturbed
  (1 px shift + 1 px erosion). It proves the pay mechanics on real
  tiles, not real extraction skill.
- The baseline is a weak brightness+morphology placeholder (mean F1
  ~0.5 on this fixture), NOT the strong fAIr-class baseline in
  DATA-PLAN.md section 7. Beating it is necessary, not sufficient,
  evidence of a good miner.

Deps: numpy, Pillow, scipy (present on the dev laptop). The protocol
core (protocol.py) stays stdlib-only; this module is the real-data layer.
"""
from __future__ import annotations

import hashlib
import json
import os

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

MINER_VIEW_FIELDS = ("tile_id", "image", "gsd_m", "imagery_attribution", "task")
# Anything matching these must never reach a miner: coordinates are a
# lookup key, pool identity lets a cheat behave honestly only on canaries.
FORBIDDEN_MINER_KEYS = {
    "geo", "bbox", "aoi_id", "pool", "split", "stratum", "transform",
    "truth", "prior", "baseline_f1", "exposure", "project_id",
    "source", "capture_date", "sha256", "licence",
}

BASELINE = {
    "name": "brightness-morphology-placeholder-v1",
    "rule": "mean(RGB) > 120 after per-tile 2-98 percentile stretch, "
            "3x3 closing then opening, drop components < 111 px "
            "(10 m2 minimum mapping unit at 0.30 m GSD)",
    "threshold": 120,
    "min_area_px": 111,
    "tuned_on": "the same 4 public-dev tiles it is reported on "
                "(threshold sweep 100-180, best 120); overfit caveat applies",
    "strength": "WEAK placeholder, not the fAIr-class strong baseline "
                "required by DATA-PLAN.md section 7",
}


def load_manifest(path: str | None = None) -> dict:
    with open(path or os.path.join(DATA, "manifest.json")) as f:
        return json.load(f)


def miner_view(entry: dict) -> dict:
    """The ONLY projection a miner receives (DATA-PLAN.md 4.2)."""
    return {
        "tile_id": entry["tile_id"],
        "image": os.path.basename(entry["imagery"]["file"]),
        "gsd_m": entry["imagery"]["gsd_m"],
        "imagery_attribution": entry["imagery"]["attribution"],
        "task": "buildings",
    }


def validate_manifest(manifest: dict) -> list[str]:
    """Licence/leak validation rules from DATA-PLAN.md 4.1, adapted to
    what this fixture actually contains. Returns a list of problems."""
    problems = []
    for e in manifest["tiles"]:
        tid = e.get("tile_id", "<missing>")
        img = e.get("imagery", {})
        if not img.get("licence") or not img.get("attribution"):
            problems.append(f"{tid}: imagery licence/attribution missing")
        if not img.get("sha256"):
            problems.append(f"{tid}: imagery sha256 missing")
        pool = e.get("pool")
        truth = e.get("truth", {})
        if pool == "public" and truth.get("kind") != "source_label":
            problems.append(f"{tid}: public pool must carry source_label truth")
        if pool == "canary" and e.get("transform") in (None, "none"):
            problems.append(f"{tid}: canary must be transformed")
        if pool == "heldout_candidate_unlabelled":
            if truth.get("kind") != "none_yet":
                problems.append(f"{tid}: unlabelled candidate must not claim truth")
            if img.get("licence") not in ("CC-BY-4.0", "CC0-1.0"):
                problems.append(f"{tid}: held-out imagery must be CC-BY/CC0, "
                                f"got {img.get('licence')}")
        if pool == "heldout":
            problems.append(f"{tid}: pool 'heldout' claimed but no private "
                            "relabel exists in this fixture")
        # Miner-view leak test, per tile.
        view = miner_view(e)
        if set(view) != set(MINER_VIEW_FIELDS):
            problems.append(f"{tid}: miner view fields {sorted(view)}")
        leaked = FORBIDDEN_MINER_KEYS & set(view)
        if leaked:
            problems.append(f"{tid}: miner view leaks {sorted(leaked)}")
        blob = json.dumps(view)
        for secret in (str(e.get("geo", {}).get("bbox")),
                       e.get("imagery", {}).get("project_id") or "\0"):
            if secret and secret != "None" and secret in blob:
                problems.append(f"{tid}: miner view contains {secret!r}")
    return problems


def rasterise_label(path: str, size: int = 512) -> np.ndarray:
    """Pixel-coordinate GeoJSON label -> boolean mask (pixel-centre-ish
    via PIL polygon fill; same rasteriser for truth and predictions)."""
    with open(path) as f:
        gj = json.load(f)
    m = Image.new("L", (size, size), 0)
    dr = ImageDraw.Draw(m)

    def rings(geom):
        if geom["type"] == "Polygon":
            yield from geom["coordinates"]
        elif geom["type"] == "MultiPolygon":
            for poly in geom["coordinates"]:
                yield from poly

    for feat in gj["features"]:
        for ring in rings(feat["geometry"]):
            if len(ring) >= 3:
                dr.polygon([(c[0], c[1]) for c in ring], fill=1)
    return np.array(m).astype(bool)


def f1_iou(pred: np.ndarray, truth: np.ndarray) -> tuple[float, float]:
    tp = int((pred & truth).sum())
    fp = int((pred & ~truth).sum())
    fn = int((~pred & truth).sum())
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 1.0
    iou = tp / (tp + fp + fn) if (tp + fp + fn) else 1.0
    return round(f1, 4), round(iou, 4)


def baseline_predict(image_path: str) -> np.ndarray:
    """Weak free baseline adapted from baseline.py's morphology idea to
    real RGB: brightness threshold + closing/opening + component filter."""
    img = np.array(Image.open(image_path).convert("RGB")).astype(float)
    m = img.mean(axis=2) > BASELINE["threshold"]
    m = ndi.binary_closing(m, np.ones((3, 3)))
    m = ndi.binary_opening(m, np.ones((3, 3)))
    lab, n = ndi.label(m)
    if n == 0:
        return m
    sizes = np.bincount(lab.ravel())
    keep = sizes >= BASELINE["min_area_px"]
    keep[0] = False
    return keep[lab]


def simulated_strong(truth: np.ndarray) -> np.ndarray:
    """SIMULATED strong miner: truth shifted 1 px and eroded 1 px.
    Labelled simulated everywhere it is reported."""
    shifted = np.zeros_like(truth)
    shifted[1:, 1:] = truth[:-1, :-1]
    return ndi.binary_erosion(shifted, np.ones((3, 3)))


def score_round(manifest: dict | None = None) -> dict:
    manifest = manifest or load_manifest()
    scored = [e for e in manifest["tiles"]
              if e["pool"] in ("public", "canary")]
    miners = ["baseline-clone", "simulated-strong", "lookup-cheat"]
    rows = {m: [] for m in miners}
    baseline_f1s = []
    for e in scored:
        truth = rasterise_label(os.path.join(DATA, e["truth"]["file"]))
        base = baseline_predict(os.path.join(DATA, e["imagery"]["file"]))
        bf1, _ = f1_iou(base, truth)
        baseline_f1s.append(bf1)
        public = (rasterise_label(os.path.join(DATA, e["truth"]["public_label_file"]))
                  if e["pool"] == "canary" else None)
        preds = {
            "baseline-clone": base,
            "simulated-strong": simulated_strong(truth),
            # Cheat: copy the public label on canaries (lookup), behave
            # like the strong miner elsewhere -- the protocol.py actor.
            "lookup-cheat": public if public is not None else simulated_strong(truth),
        }
        for m in miners:
            f1, iou = f1_iou(preds[m], truth)
            row = {"tile_id": e["tile_id"], "pool": e["pool"],
                   "f1": f1, "iou": iou, "baseline_f1": bf1}
            if public is not None:
                pf1, piou = f1_iou(preds[m], public)
                row["iou_vs_public_label"] = piou
                if piou > 0.9 and iou < 0.7:
                    row["copy_detected"] = True
            rows[m].append(row)
    mean_base = round(sum(baseline_f1s) / len(baseline_f1s), 4)
    out = {"n_tiles_scored": len(scored),
           "pools": {p: sum(1 for e in scored if e["pool"] == p)
                     for p in ("public", "canary")},
           "mean_baseline_f1": mean_base,
           "baseline": BASELINE,
           "miners": {}}
    for m in miners:
        mf1 = round(sum(r["f1"] for r in rows[m]) / len(rows[m]), 4)
        miou = round(sum(r["iou"] for r in rows[m]) / len(rows[m]), 4)
        copy = any(r.get("copy_detected") for r in rows[m])
        weight = 0.0 if copy else round(max(0.0, mf1 - mean_base) ** 2, 6)
        out["miners"][m] = {"mean_f1": mf1, "mean_iou": miou,
                            "canary_copy_detected": copy,
                            "reward_weight": weight, "per_tile": rows[m]}
    total = sum(v["reward_weight"] for v in out["miners"].values()) or 1.0
    for v in out["miners"].values():
        v["emission_share"] = round(v["reward_weight"] / total, 4)
    # Why SpaceNet can never be held-out: lookup on public tiles is perfect.
    out["public_lookup_f1"] = 1.0
    out["public_lookup_note"] = ("Returning the published SpaceNet label "
                                 "scores F1 1.0 on public tiles by "
                                 "construction; held-out tiles must use "
                                 "imagery whose labels we create privately.")
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


if __name__ == "__main__":
    manifest = load_manifest()
    problems = validate_manifest(manifest)
    print(json.dumps({"manifest_problems": problems,
                      "round": score_round(manifest)}, indent=2))
