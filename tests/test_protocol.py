import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from protocol import *

def test_iou_f1_identity_and_empty():
    m = rect_mask(8,8,[(1,1,4,4)])
    assert iou(m,m)==1.0 and f1(m,m)==1.0
    e = empty_mask(8,8)
    assert iou(e,e)==1.0 and iou(m,e)==0.0

def test_baseline_clone_earns_zero():
    r = run_round()
    assert r["miners"]["baseline-clone"]["reward_weight"] == 0.0
    assert r["miners"]["baseline-clone"]["emission_share"] == 0.0

def test_strong_miner_beats_baseline_and_earns():
    r = run_round()
    s = r["miners"]["strong-miner"]
    assert s["mean_f1"] > s["baseline_f1"], s
    assert s["reward_weight"] > 0 and s["emission_share"] == 1.0

def test_lookup_cheat_caught_by_canary_and_zeroed():
    r = run_round()
    c = r["miners"]["lookup-cheat"]
    assert c["canary_copy_detected"] is True
    assert c["reward_weight"] == 0.0 and c["emission_share"] == 0.0

def test_hidden_truth_not_in_miner_view():
    t = make_synthetic_tile(42, canary=True)
    view = t.miner_view()
    assert "hidden_truth" not in view and "public_label" not in view
    assert t.commitment() != make_synthetic_tile(43).commitment()

def test_canary_jitter_moves_truth():
    t = make_synthetic_tile(7, canary=True)
    assert iou(t.hidden_truth, t.public_label) < 0.9

def test_deterministic_round():
    assert run_round()["miners"]["strong-miner"]["mean_f1"] == \
           run_round()["miners"]["strong-miner"]["mean_f1"]


if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    for name, fn in fns:
        fn()
        print(f"PASS {name}")
    print(f"{len(fns)}/{len(fns)} protocol tests passed")
