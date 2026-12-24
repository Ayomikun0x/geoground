"""GeoGround protocol core: hidden-truth scoring, baseline-beat pay, anti-copy.

Design invariants (auditable):
1. Validator holds hidden ground-truth masks; miners only receive tile features.
2. A miner is paid ONLY for beating the free baseline on hidden tiles:
   reward_weight = max(0, miner_f1 - baseline_f1) ** 2  (quadratic, anti-noise)
3. Anti-copy: canary tiles are jitter-transformed versions of public tiles.
   A response matching the *public* (untransformed) label while missing the
   transformed truth is flagged as lookup-copying and zeroed.
4. Scores are IoU + F1 on raster masks; polygons are rasterised rectangles
   in this local sample (GeoJSON polygon rasterisation is the testnet step).
"""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib, json, random

Mask = list[list[int]]  # rows of 0/1

def empty_mask(h: int, w: int) -> Mask:
    return [[0]*w for _ in range(h)]

def rect_mask(h: int, w: int, rects: list[tuple[int,int,int,int]]) -> Mask:
    """rects: (y0,x0,y1,x1) exclusive end."""
    m = empty_mask(h, w)
    for y0,x0,y1,x1 in rects:
        for y in range(max(0,y0), min(h,y1)):
            for x in range(max(0,x0), min(w,x1)):
                m[y][x] = 1
    return m

def iou(a: Mask, b: Mask) -> float:
    inter = union = 0
    for ra, rb in zip(a, b):
        for va, vb in zip(ra, rb):
            inter += va & vb
            union += va | vb
    return inter/union if union else 1.0

def f1(a: Mask, b: Mask) -> float:
    tp = fp = fn = 0
    for ra, rb in zip(a, b):
        for va, vb in zip(ra, rb):
            tp += va & vb; fp += va & (1-vb); fn += (1-va) & vb
    denom = 2*tp + fp + fn
    return 2*tp/denom if denom else 1.0

def shift_mask(m: Mask, dy: int, dx: int) -> Mask:
    h, w = len(m), len(m[0])
    out = empty_mask(h, w)
    for y in range(h):
        for x in range(w):
            if m[y][x]:
                ny, nx = y+dy, x+dx
                if 0 <= ny < h and 0 <= nx < w:
                    out[ny][nx] = 1
    return out

@dataclass
class Tile:
    tile_id: str
    features: Mask            # what miner sees (noisy observation)
    hidden_truth: Mask        # validator only
    public_label: Mask | None = None   # canary: public untransformed label
    is_canary: bool = False
    def miner_view(self) -> dict:
        return {"tile_id": self.tile_id, "features": self.features,
                "height": len(self.features), "width": len(self.features[0])}
    def commitment(self) -> str:
        """Hash commitment so validator cannot move truth after seeing answers."""
        payload = json.dumps(self.hidden_truth).encode()
        return hashlib.sha256(payload).hexdigest()

def make_synthetic_tile(seed: int, h: int = 32, w: int = 32,
                        canary: bool = False) -> Tile:
    """Private synthetic fixture: buildings = rectangles, observation = truth
    with boundary noise + speckle. Canary tiles jitter truth by (dy,dx) while
    public_label keeps the untransformed copy a lookup-cheat would return."""
    rng = random.Random(seed)
    rects = []
    for _ in range(rng.randint(3, 6)):
        bh, bw = rng.randint(4, 9), rng.randint(4, 10)
        y0, x0 = rng.randint(1, h-bh-1), rng.randint(1, w-bw-1)
        rects.append((y0, x0, y0+bh, x0+bw))
    truth = rect_mask(h, w, rects)
    public = None
    if canary:
        public = [row[:] for row in truth]
        truth = shift_mask(truth, dy=rng.choice([-3,-2,2,3]), dx=rng.choice([-3,-2,2,3]))
    # noisy observation of (possibly transformed) truth
    obs = [row[:] for row in truth]
    for y in range(h):
        for x in range(w):
            r = rng.random()
            if obs[y][x] and r < 0.08: obs[y][x] = 0       # dropout
            elif not obs[y][x] and r < 0.02: obs[y][x] = 1 # speckle
    return Tile(f"tile-{seed}", obs, truth, public, canary)

def baseline_miner(view: dict) -> Mask:
    """Free baseline: threshold observation, drop isolated speckle pixels.
    This is the bar every paid miner must beat on hidden truth."""
    f = view["features"]; h, w = len(f), len(f[0])
    out = empty_mask(h, w)
    for y in range(h):
        for x in range(w):
            if not f[y][x]: continue
            neigh = sum(f[ny][nx] for ny in range(max(0,y-1),min(h,y+2))
                        for nx in range(max(0,x-1),min(w,x+2))) - 1
            if neigh >= 2: out[y][x] = 1
    return out

def strong_miner(view: dict) -> Mask:
    """Reference good miner: baseline + hole filling (majority filter)."""
    base = baseline_miner(view); h, w = len(base), len(base[0])
    out = [row[:] for row in base]
    for y in range(h):
        for x in range(w):
            neigh = sum(base[ny][nx] for ny in range(max(0,y-1),min(h,y+2))
                        for nx in range(max(0,x-1),min(w,x+2)))
            if neigh >= 6: out[y][x] = 1
            elif neigh <= 2: out[y][x] = 0
    return out

@dataclass
class MinerResult:
    miner_id: str
    mean_iou: float; mean_f1: float; baseline_f1: float
    canary_copy_detected: bool
    reward_weight: float
    per_tile: list = field(default_factory=list)

def validate(miner_id: str, tiles: list[Tile], responses: dict[str, Mask]) -> MinerResult:
    rows, copy_flag = [], False
    for t in tiles:
        resp = responses[t.tile_id]
        base = baseline_miner(t.miner_view())
        row = {"tile_id": t.tile_id, "canary": t.is_canary,
               "iou": round(iou(resp, t.hidden_truth),4),
               "f1": round(f1(resp, t.hidden_truth),4),
               "baseline_f1": round(f1(base, t.hidden_truth),4)}
        if t.is_canary and t.public_label is not None:
            # Lookup cheat signature: matches public label, misses hidden truth
            if iou(resp, t.public_label) > 0.9 and iou(resp, t.hidden_truth) < 0.7:
                copy_flag = True; row["copy_detected"] = True
        rows.append(row)
    mf1 = sum(r["f1"] for r in rows)/len(rows)
    bf1 = sum(r["baseline_f1"] for r in rows)/len(rows)
    miou = sum(r["iou"] for r in rows)/len(rows)
    weight = 0.0 if copy_flag else max(0.0, mf1-bf1)**2
    return MinerResult(miner_id, round(miou,4), round(mf1,4), round(bf1,4),
                       copy_flag, round(weight,6), rows)

def run_round(n_tiles: int = 24, seed0: int = 1000) -> dict:
    tiles = [make_synthetic_tile(seed0+i, canary=(i % 6 == 5)) for i in range(n_tiles)]
    miners = {
        "baseline-clone": lambda v: baseline_miner(v),
        "strong-miner": lambda v: strong_miner(v),
        # cheat: returns public label on canaries (simulated lookup), strong else
        "lookup-cheat": None,
    }
    results = {}
    for mid, fn in miners.items():
        responses = {}
        for t in tiles:
            if mid == "lookup-cheat" and t.is_canary and t.public_label:
                responses[t.tile_id] = [r[:] for r in t.public_label]
            elif mid == "lookup-cheat":
                responses[t.tile_id] = strong_miner(t.miner_view())
            else:
                responses[t.tile_id] = fn(t.miner_view())
        r = validate(mid, tiles, responses)
        results[mid] = {"mean_iou": r.mean_iou, "mean_f1": r.mean_f1,
                        "baseline_f1": r.baseline_f1,
                        "canary_copy_detected": r.canary_copy_detected,
                        "reward_weight": r.reward_weight, "per_tile": r.per_tile}
    total = sum(r["reward_weight"] for r in results.values()) or 1.0
    for r in results.values():
        r["emission_share"] = round(r["reward_weight"]/total, 4)
    return {"n_tiles": n_tiles, "canaries": sum(t.is_canary for t in tiles),
            "commitments": {t.tile_id: t.commitment()[:16] for t in tiles[:3]},
            "miners": results}

if __name__ == "__main__":
    print(json.dumps(run_round(), indent=2))
