"""Neuron tests: import-safe stubs, synapse hygiene, local round, weights.

Plain asserts (pytest-compatible, also runnable directly:
``python3 tests/test_neurons.py``) since pytest may not be installed.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from protocol import empty_mask, make_synthetic_tile
from neurons import (
    HAS_BITTENSOR, GeoGroundMiner, GeoGroundSynapse, GeoGroundValidator,
    LocalAxon, LocalDendrite, WeightSetter, run_local_round,
)


def _raises(fn, exc=ValueError):
    try:
        fn()
    except exc:
        return True
    return False


def test_import_safe_and_stub_types():
    # Works whether or not bittensor is installed; locally it is not,
    # so the dataclass synapse + LocalAxon/LocalDendrite path is used.
    assert isinstance(HAS_BITTENSOR, bool)
    miner = GeoGroundMiner("m1", strategy="strong")
    axon = miner.build_axon()
    if not HAS_BITTENSOR:
        assert isinstance(axon, LocalAxon)
    assert isinstance(LocalDendrite(), LocalDendrite)


def test_synapse_roundtrip_and_no_truth_leakage():
    tile = make_synthetic_tile(42, canary=True)
    syn = GeoGroundSynapse.from_tile(tile)
    assert syn.tile_id == tile.tile_id
    assert syn.commitment == tile.commitment()
    assert syn.mask is None
    data = syn.to_dict()
    assert "hidden_truth" not in data and "public_label" not in data
    back = GeoGroundSynapse.from_dict(data)
    assert back.to_dict() == data
    # ground truth keys are rejected outright, not silently dropped
    assert _raises(lambda: GeoGroundSynapse.from_dict(
        {**data, "hidden_truth": tile.hidden_truth}))
    assert _raises(lambda: GeoGroundSynapse.from_dict(
        {**data, "public_label": tile.public_label}))


def test_synapse_validation_rejects_bad_shapes_and_values():
    tile = make_synthetic_tile(7)
    syn = GeoGroundSynapse.from_tile(tile)
    bad = syn.to_dict(); bad["height"] += 1
    assert _raises(lambda: GeoGroundSynapse.from_dict(bad))
    bad = syn.to_dict(); bad["features"][0][0] = 2
    assert _raises(lambda: GeoGroundSynapse.from_dict(bad))
    bad = syn.to_dict(); bad["mask"] = [[0, 1]]  # wrong shape response
    assert _raises(lambda: GeoGroundSynapse.from_dict(bad))
    bad = syn.to_dict(); bad["tile_id"] = ""
    assert _raises(lambda: GeoGroundSynapse.from_dict(bad))


def test_miner_forward_fills_mask_without_mutating_features():
    tile = make_synthetic_tile(1000)
    syn = GeoGroundSynapse.from_tile(tile)
    features_before = [row[:] for row in syn.features]
    miner = GeoGroundMiner("strong-miner", strategy="strong")
    resp = miner.forward(syn)
    assert resp.miner_id == "strong-miner"
    assert resp.mask is not None
    assert len(resp.mask) == resp.height and len(resp.mask[0]) == resp.width
    assert all(v in (0, 1) for row in resp.mask for v in row)
    assert resp.features == features_before
    assert resp.process_time_ms is not None and resp.process_time_ms >= 0
    assert miner.queries_served == 1
    assert _raises(lambda: GeoGroundMiner("x", strategy="nope"))


def test_axon_stub_lifecycle_blacklist_priority():
    miner = GeoGroundMiner("m1", strategy="baseline")
    axon = miner.build_axon(netuid=999).start()
    assert axon.running is True and axon.served_netuid == 999
    syn = GeoGroundSynapse.from_tile(make_synthetic_tile(3))
    assert miner.blacklist(syn) == (False, "")
    assert miner.priority(syn) == 0.0
    resp = axon.handle(syn)
    assert resp.mask is not None
    malformed = GeoGroundSynapse(tile_id="t", features=[[0, 1]], height=5, width=2)
    blocked, reason = miner.blacklist(malformed)
    assert blocked is True and "malformed" in reason
    assert _raises(lambda: axon.handle(malformed), PermissionError)
    axon.stop()
    assert axon.running is False


def test_dendrite_deep_copy_isolation():
    syn = GeoGroundSynapse.from_tile(make_synthetic_tile(11))

    def mutator(view):
        view["features"][0][0] = 1 - view["features"][0][0]  # trash its copy
        return empty_mask(view["height"], view["width"])

    miners = {
        "mutator": GeoGroundMiner("mutator", strategy=mutator),
        "strong": GeoGroundMiner("strong", strategy="strong"),
    }
    original_features = [row[:] for row in syn.features]
    out = LocalDendrite().query(miners, syn)
    assert out["mutator"][1] is None and out["strong"][1] is None
    assert syn.mask is None and syn.features == original_features
    assert out["strong"][0].features == original_features


def test_local_round_baseline_zero_strong_earns_weights_dry_run():
    r = run_local_round()
    assert r["n_tiles"] == 24 and r["canaries"] == 4
    assert len(r["commitments"]) == 3
    base, strong = r["miners"]["baseline-clone"], r["miners"]["strong-miner"]
    assert base["reward_weight"] == 0.0 and base["emission_share"] == 0.0
    assert strong["mean_f1"] > strong["baseline_f1"]
    assert strong["reward_weight"] > 0 and strong["emission_share"] == 1.0
    assert strong["canary_copy_detected"] is False
    w = r["weights"]
    assert w["miner_ids"] == ["baseline-clone", "strong-miner"]
    assert w["uids"] == [0, 1] and w["weights"] == [0.0, 1.0]
    assert w["dry_run"] is True and w["submitted"] is False


def test_validator_catches_canary_lookup_cheat_via_synapse_path():
    tiles = [make_synthetic_tile(2000 + i, canary=(i % 6 == 5)) for i in range(12)]
    by_id = {t.tile_id: t for t in tiles}

    def cheat(view):
        t = by_id[view["tile_id"]]  # simulated public-label lookup
        if t.is_canary and t.public_label:
            return [row[:] for row in t.public_label]
        return GeoGroundMiner("tmp", strategy="strong").strategy(view)

    validator = GeoGroundValidator(miners={
        "lookup-cheat": GeoGroundMiner("lookup-cheat", strategy=cheat),
        "strong-miner": GeoGroundMiner("strong-miner", strategy="strong"),
    })
    r = validator.run_round(tiles=tiles)
    assert r["miners"]["lookup-cheat"]["canary_copy_detected"] is True
    assert r["miners"]["lookup-cheat"]["reward_weight"] == 0.0
    assert r["miners"]["strong-miner"]["emission_share"] == 1.0


def test_failing_miner_scored_empty_not_crashing_round():
    def boom(view):
        raise RuntimeError("model exploded")

    validator = GeoGroundValidator(miners={
        "broken": GeoGroundMiner("broken", strategy=boom),
        "strong-miner": GeoGroundMiner("strong-miner", strategy="strong"),
    })
    r = validator.run_round(n_tiles=6, seed0=3000)
    assert len(r["miners"]["broken"]["errors"]) == 6
    assert r["miners"]["broken"]["reward_weight"] == 0.0
    assert r["miners"]["strong-miner"]["reward_weight"] > 0


def test_weight_setter_normalises_records_and_validates():
    setter = WeightSetter()
    assert setter.live_ready is False
    rec = setter.set_weights(uids=[0, 1, 2], weights=[1.0, 3.0, 0.0])
    assert rec["weights"] == [0.25, 0.75, 0.0]
    assert rec["dry_run"] is True and rec["submitted"] is False
    assert setter.history == [rec]
    # all-zero round stays all-zero (no divide-by-zero, no fake winner)
    assert setter.set_weights([0, 1], [0.0, 0.0])["weights"] == [0.0, 0.0]
    assert _raises(lambda: setter.set_weights([0], [1.0, 2.0]))
    assert _raises(lambda: setter.set_weights([0, 1], [1.0, -0.5]))
    # live opt-in without wallet/subtensor/netuid still cannot go live
    assert WeightSetter(enable_live=True).live_ready is False


def test_local_round_deterministic():
    a, b = run_local_round(), run_local_round()
    assert a["miners"]["strong-miner"]["mean_f1"] == b["miners"]["strong-miner"]["mean_f1"]
    assert a["weights"]["weights"] == b["weights"]["weights"]


if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    for name, fn in fns:
        fn()
        print(f"PASS {name}")
    print(f"{len(fns)}/{len(fns)} neuron tests passed")
