"""CLI + live-chain wiring tests, all with duck-typed fakes.

No bittensor install, wallet, network or spend: the live paths
(metagraph sync, dendrite query, set_weights) are exercised against
fakes with the SDK's shape, which is exactly the surface chain.py /
validator.py depend on.  Real-SDK branches remain untested until the
package is installed on the operator machine -- stated, not hidden.
"""
import sys, os, json, io, contextlib
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from protocol import make_synthetic_tile, strong_miner
from neurons import GeoGroundMiner, GeoGroundSynapse, WeightSetter
from neurons.chain import MetagraphSnapshot, sync_metagraph
from neurons.miner import parse_args as miner_args, main as miner_main
from neurons.validator import (
    LiveDendrite, parse_args as validator_args, main as validator_main,
    run_live_round,
)


def _raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    return False


class FakeMetagraph:
    netuid = 999
    block = 12345
    uids = [0, 1, 2]
    hotkeys = ["hk-validator", "hk-miner-a", "hk-miner-b"]
    axons = ["axon0", "axon1", "axon2"]
    S = [10.0, 2.5, 0.0]

    def sync(self, subtensor=None):
        self.synced = True


class FakeSubtensor:
    def __init__(self):
        self.weight_calls = []

    def metagraph(self, netuid):
        assert netuid == 999
        return FakeMetagraph()

    def set_weights(self, netuid, wallet, uids, weights, wait_for_inclusion=False):
        self.weight_calls.append((netuid, list(uids), list(weights),
                                  wait_for_inclusion))
        return True


class FakeHotkey:
    ss58_address = "hk-validator"


class FakeWallet:
    hotkey = FakeHotkey()


class FakeDendrite:
    """Async query like current SDK; strong miner on axon1, dead axon2."""
    async def query(self, axons, synapse, deserialize=False, timeout=None):
        out = []
        for axon in axons:
            resp = synapse.copy()
            if axon == "axon1":
                resp.mask = strong_miner(resp.miner_view())
                resp.miner_id = "miner-a"
            out.append(resp)  # axon2: mask stays None -> scored empty
        return out


def test_cli_defaults_are_test_network_dry_run():
    m = miner_args([])
    assert m.network == "test" and m.live is False and m.netuid is None
    v = validator_args(["--netuid", "999", "--network", "test"])
    assert v.netuid == 999 and v.network == "test" and v.live is False
    # subnet-template spellings also parse
    m2 = miner_args(["--subtensor.network", "test", "--wallet.name", "w",
                     "--axon.port", "8091"])
    assert m2.wallet_name == "w" and m2.axon_port == 8091


def test_cli_dry_runs_exit_zero_and_touch_no_chain():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert miner_main(["--netuid", "999", "--network", "test"]) == 0
    out = json.loads(buf.getvalue())
    assert out["mode"] == "dry-run" and out["building_px"] > 0
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert validator_main(["--tiles", "6"]) == 0
    out = json.loads(buf.getvalue())
    assert out["mode"] == "dry-run" and out["weights"]["dry_run"] is True


def test_cli_live_without_sdk_or_wallet_fails_fast():
    # No bittensor here: --live must refuse cleanly, never half-start.
    assert _raises(lambda: miner_main(["--live", "--netuid", "999"]),
                   SystemExit)
    assert _raises(lambda: validator_main(["--live"]), SystemExit)


def test_metagraph_snapshot_from_fake_and_local():
    snap = sync_metagraph(FakeSubtensor(), 999)
    assert snap.uids == [0, 1, 2] and snap.block == 12345
    assert snap.uid_for_hotkey("hk-miner-a") == 1
    assert snap.uid_for_hotkey("hk-nobody") is None
    assert snap.stake_for_hotkey("hk-validator") == 10.0
    assert snap.miner_uids(exclude_hotkey="hk-validator") == [1, 2]
    assert snap.axons_for([2, 1]) == ["axon2", "axon1"]
    local = MetagraphSnapshot.local(["a", "b"], netuid=999)
    assert local.uids == [0, 1] and local.hotkeys == ["a", "b"]


def test_miner_blacklist_priority_use_metagraph():
    snap = sync_metagraph(FakeSubtensor(), 999)
    miner = GeoGroundMiner("m", metagraph=snap)
    syn = GeoGroundSynapse.from_tile(make_synthetic_tile(5))

    class D:  # dendrite info the SDK attaches to a synapse
        hotkey = "hk-validator"
    syn.dendrite = D()
    assert miner.blacklist(syn) == (False, "")
    assert miner.priority(syn) == 10.0
    syn.dendrite.hotkey = "hk-stranger"
    blocked, reason = miner.blacklist(syn)
    assert blocked is True and "not registered" in reason
    assert miner.priority(syn) == 0.0


def test_live_round_scores_and_sets_weights_via_fakes():
    subtensor = FakeSubtensor()
    r = run_live_round(subtensor, FakeWallet(), netuid=999, n_tiles=12,
                       dendrite=FakeDendrite())
    assert r["mode"] == "live" and "synthetic" in r["tiles"]
    assert set(r["miners"]) == {"1", "2"}  # validator uid 0 excluded
    assert r["miners"]["1"]["reward_weight"] > 0
    assert r["miners"]["2"]["reward_weight"] == 0.0
    assert len(r["miners"]["2"]["errors"]) == 12  # dead miner, no crash
    assert r["weights"]["submitted"] is True
    assert subtensor.weight_calls == [(999, [1, 2], [1.0, 0.0], True)]


def test_live_dendrite_short_response_and_weight_setter_fallback():
    class ShortDendrite:
        def query(self, axons, synapse, deserialize=False, timeout=None):
            resp = synapse.copy()
            resp.mask = strong_miner(resp.miner_view())
            return [resp]  # one short, sync (old SDK style)
    syn = GeoGroundSynapse.from_tile(make_synthetic_tile(9))
    out = LiveDendrite(dendrite=ShortDendrite()).query_axons(["a", "b"], syn)
    assert out[0][1] is None and out[1][0] is None and "no response" in out[1][1]

    class OldSubtensor:  # no wait_for_inclusion kwarg
        def set_weights(self, netuid, wallet, uids, weights):
            return "ok-old"
    setter = WeightSetter(subtensor=OldSubtensor(), wallet=FakeWallet(),
                          netuid=999, enable_live=True)
    assert setter.live_ready is True
    rec = setter.set_weights([1, 2], [3.0, 1.0])
    assert rec["submitted"] is True and rec["weights"] == [0.75, 0.25]


if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    for name, fn in fns:
        fn()
        print(f"PASS {name}")
    print(f"{len(fns)}/{len(fns)} cli/chain tests passed")
