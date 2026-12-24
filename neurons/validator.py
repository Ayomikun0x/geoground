"""GeoGround validator neuron: dendrite, scoring round, set_weights, CLI.

Flow per round (mirrors the live subnet, fully in-process locally):
  1. Build tiles; publish SHA-256 commitments of hidden truth first.
  2. Dendrite sends each miner its own deep copy of the synapse
     (features only -- truth never leaves the validator).
  3. Score responses with protocol.validate(): baseline-beat quadratic
     reward, canary lookup-copy zeroed. A miner that errors or returns
     a malformed mask is scored on an empty mask, never crashes the round.
  4. Normalise reward weights to emission shares and hand them to the
     weight setter. Locally that is a dry-run stub recording the call;
     a real ``subtensor.set_weights`` happens only if the caller passes
     ``enable_live=True`` plus their own subtensor/wallet/netuid.
     Nothing here signs up, spends, or creates a seed/wallet.
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import sys
import time
from typing import Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from protocol import empty_mask, make_synthetic_tile, validate  # noqa: E402

try:
    from .chain import (
        MetagraphSnapshot, add_chain_args, build_subtensor, load_wallet,
        require_live, sdk_class, sync_metagraph,
    )
    from .miner import GeoGroundMiner
    from .synapse import GeoGroundSynapse, HAS_BITTENSOR
except ImportError:  # run as a loose script inside neurons/
    from chain import (  # type: ignore
        MetagraphSnapshot, add_chain_args, build_subtensor, load_wallet,
        require_live, sdk_class, sync_metagraph,
    )
    from miner import GeoGroundMiner  # type: ignore
    from synapse import GeoGroundSynapse, HAS_BITTENSOR  # type: ignore


class LocalDendrite:
    """In-process stand-in for bt.dendrite.query.

    Each miner receives a deep copy of the synapse, so one miner's
    response (or mutation) can never contaminate another's.
    """

    def query(self, miners: dict, synapse: GeoGroundSynapse) -> dict:
        """miners: {miner_id: GeoGroundMiner}. Returns
        {miner_id: (response_synapse_or_None, error_or_None)}."""
        out = {}
        for miner_id, miner in miners.items():
            try:
                resp = miner.forward(synapse.copy())
                resp.validate()
                if resp.mask is None:
                    raise ValueError("miner returned no mask")
                out[miner_id] = (resp, None)
            except Exception as exc:  # miner fault must not kill the round
                out[miner_id] = (None, f"{type(exc).__name__}: {exc}")
        return out


class LiveDendrite:
    """Real ``bt.Dendrite`` query path (subnet-template pattern).

    Queries miner axons from the metagraph; each miner gets its own
    synapse copy.  SDK ``dendrite.query`` is async in current releases
    and sync in older ones, so both are handled.  A miner that times
    out, errors or returns no mask yields ``(None, error)`` and is
    scored on an empty mask by the validator -- never crashes a round.
    Construction needs the SDK + an operator wallet; tests inject a
    duck-typed fake dendrite instead.
    """

    def __init__(self, wallet=None, dendrite=None, timeout: float = 12.0):
        self.timeout = timeout
        if dendrite is not None:
            self.dendrite = dendrite
        else:  # pragma: no cover - needs SDK + operator wallet
            self.dendrite = sdk_class("Dendrite", "dendrite")(wallet=wallet)

    def query_axons(self, axons: list, synapse: GeoGroundSynapse) -> list:
        """Query ``axons``; returns [(response_or_None, error_or_None)]."""
        async def _run():
            result = self.dendrite.query(
                axons=axons,
                synapse=synapse.copy(),
                deserialize=False,
                timeout=self.timeout,
            )
            if inspect.isawaitable(result):
                result = await result
            return result

        try:
            responses = asyncio.run(_run())
        except Exception as exc:
            return [(None, f"{type(exc).__name__}: {exc}")] * len(axons)
        out = []
        for resp in responses:
            try:
                if resp is None or getattr(resp, "mask", None) is None:
                    raise ValueError("miner returned no mask")
                resp.validate()
                out.append((resp, None))
            except Exception as exc:
                out.append((None, f"{type(exc).__name__}: {exc}"))
        # A short response list must not silently drop miners.
        while len(out) < len(axons):
            out.append((None, "no response from miner"))
        return out


class WeightSetter:
    """Weight-setting stub (dry-run by default).

    Validates and normalises weights, records every call in ``history``.
    Live submission is opt-in only: ``enable_live=True`` AND caller-
    supplied ``subtensor``, ``wallet`` and ``netuid``. Without all of
    those it stays a recording stub -- no chain, no spend, no seed.
    """

    def __init__(self, subtensor=None, wallet=None, netuid: Optional[int] = None,
                 enable_live: bool = False):
        self.subtensor = subtensor
        self.wallet = wallet
        self.netuid = netuid
        self.enable_live = enable_live
        self.history: list[dict] = []

    @property
    def live_ready(self) -> bool:
        # Duck-typed on purpose: a caller-supplied subtensor/wallet is
        # the opt-in, whether it is the real SDK or a test fake.  The
        # enable_live flag plus all three objects are still required.
        return bool(
            self.enable_live
            and self.subtensor is not None and self.wallet is not None
            and self.netuid is not None
        )

    def set_weights(self, uids: list[int], weights: list[float]) -> dict:
        if len(uids) != len(weights):
            raise ValueError(f"uids/weights length mismatch: {len(uids)} vs {len(weights)}")
        if any(w < 0 for w in weights):
            raise ValueError("weights must be non-negative")
        total = sum(weights)
        normalised = [round(w / total, 6) if total > 0 else 0.0 for w in weights]
        record = {
            "uids": list(uids),
            "weights": normalised,
            "netuid": self.netuid,
            "dry_run": not self.live_ready,
            "submitted": False,
        }
        if self.live_ready:
            # Current SDK: set_weights(netuid, wallet, uids, weights,
            # wait_for_inclusion=...).  Older/duck-typed clients may
            # not accept the kwarg; retry without it rather than fail
            # a whole scoring round on a signature difference.
            try:
                result = self.subtensor.set_weights(
                    netuid=self.netuid, wallet=self.wallet,
                    uids=list(uids), weights=normalised,
                    wait_for_inclusion=True,
                )
            except TypeError:
                result = self.subtensor.set_weights(
                    netuid=self.netuid, wallet=self.wallet,
                    uids=list(uids), weights=normalised,
                )
            record["submitted"] = True
            record["result"] = str(result)
        self.history.append(record)
        return record


class GeoGroundValidator:
    def __init__(self, miners: dict, weight_setter: Optional[WeightSetter] = None,
                 dendrite: Optional[LocalDendrite] = None):
        if not miners:
            raise ValueError("validator needs at least one miner")
        self.miners = dict(miners)  # miner_id -> GeoGroundMiner, uid = index
        self.weight_setter = weight_setter or WeightSetter()
        self.dendrite = dendrite or LocalDendrite()

    def run_round(self, n_tiles: int = 24, seed0: int = 1000,
                  tiles: Optional[list] = None) -> dict:
        if tiles is None:
            tiles = [make_synthetic_tile(seed0 + i, canary=(i % 6 == 5))
                     for i in range(n_tiles)]
        # 1. Commitments published before any answer is seen.
        commitments = {t.tile_id: t.commitment() for t in tiles}
        # 2. Query every miner on every tile (features only).
        responses: dict[str, dict] = {mid: {} for mid in self.miners}
        errors: dict[str, list] = {mid: [] for mid in self.miners}
        for tile in tiles:
            synapse = GeoGroundSynapse.from_tile(tile)
            for miner_id, (resp, err) in self.dendrite.query(self.miners, synapse).items():
                if resp is not None:
                    responses[miner_id][tile.tile_id] = resp.mask
                else:
                    responses[miner_id][tile.tile_id] = empty_mask(
                        len(tile.features), len(tile.features[0]))
                    errors[miner_id].append({"tile_id": tile.tile_id, "error": err})
        # 3. Score against hidden truth (protocol invariants apply).
        results = {}
        for miner_id in self.miners:
            r = validate(miner_id, tiles, responses[miner_id])
            results[miner_id] = {
                "mean_iou": r.mean_iou, "mean_f1": r.mean_f1,
                "baseline_f1": r.baseline_f1,
                "canary_copy_detected": r.canary_copy_detected,
                "reward_weight": r.reward_weight,
                "errors": errors[miner_id],
                "per_tile": r.per_tile,
            }
        total = sum(r["reward_weight"] for r in results.values())
        for r in results.values():
            r["emission_share"] = round(r["reward_weight"] / total, 4) if total else 0.0
        # 4. Weights: uid = position in the miners dict (local metagraph).
        miner_ids = list(self.miners)
        weight_record = self.weight_setter.set_weights(
            uids=list(range(len(miner_ids))),
            weights=[results[mid]["reward_weight"] for mid in miner_ids],
        )
        return {
            "n_tiles": len(tiles),
            "canaries": sum(t.is_canary for t in tiles),
            "commitments": {k: v[:16] for k, v in list(commitments.items())[:3]},
            "miners": results,
            "weights": {"miner_ids": miner_ids, **weight_record},
            "bittensor_installed": HAS_BITTENSOR,
        }


def run_live_round(subtensor, wallet, netuid: int, n_tiles: int = 24,
                   seed0: int = 1000, timeout: float = 12.0,
                   dendrite=None, set_weights: bool = True) -> dict:
    """One live scoring round against miners on ``netuid``.

    Syncs the metagraph, queries every registered miner axon except
    the validator's own hotkey, scores with the same protocol
    invariants as the local round, and (unless ``set_weights=False``)
    submits normalised weights via ``subtensor.set_weights``.
    Tiles are synthetic until held-out licensed tiles land; that is
    stated in the result, never hidden.
    """
    snapshot = sync_metagraph(subtensor, netuid)
    own_hotkey = getattr(getattr(wallet, "hotkey", None), "ss58_address", None)
    uids = snapshot.miner_uids(exclude_hotkey=own_hotkey)
    if not uids:
        raise RuntimeError(f"no miners registered on netuid {netuid}")
    axons = snapshot.axons_for(uids)
    live_dendrite = LiveDendrite(wallet=wallet, dendrite=dendrite,
                                 timeout=timeout)
    tiles = [make_synthetic_tile(seed0 + i, canary=(i % 6 == 5))
             for i in range(n_tiles)]
    commitments = {t.tile_id: t.commitment() for t in tiles}
    responses: dict[int, dict] = {uid: {} for uid in uids}
    errors: dict[int, list] = {uid: [] for uid in uids}
    for tile in tiles:
        synapse = GeoGroundSynapse.from_tile(tile)
        for uid, (resp, err) in zip(uids, live_dendrite.query_axons(axons, synapse)):
            if resp is not None:
                responses[uid][tile.tile_id] = resp.mask
            else:
                responses[uid][tile.tile_id] = empty_mask(
                    len(tile.features), len(tile.features[0]))
                errors[uid].append({"tile_id": tile.tile_id, "error": err})
    results = {}
    for uid in uids:
        r = validate(f"uid-{uid}", tiles, responses[uid])
        results[str(uid)] = {
            "mean_iou": r.mean_iou, "mean_f1": r.mean_f1,
            "baseline_f1": r.baseline_f1,
            "canary_copy_detected": r.canary_copy_detected,
            "reward_weight": r.reward_weight, "errors": errors[uid],
        }
    setter = WeightSetter(subtensor=subtensor, wallet=wallet, netuid=netuid,
                          enable_live=set_weights)
    weight_record = setter.set_weights(
        uids=uids,
        weights=[results[str(uid)]["reward_weight"] for uid in uids],
    )
    return {
        "mode": "live", "netuid": netuid, "n_tiles": len(tiles),
        "canaries": sum(t.is_canary for t in tiles),
        "tiles": "synthetic (held-out licensed tiles pending)",
        "commitments": {k: v[:16] for k, v in list(commitments.items())[:3]},
        "miners": results, "weights": weight_record,
        "bittensor_installed": HAS_BITTENSOR,
    }


def run_local_round(n_tiles: int = 24, seed0: int = 1000) -> dict:
    """Default local round: baseline-clone vs strong miner, dry-run weights."""
    validator = GeoGroundValidator(miners={
        "baseline-clone": GeoGroundMiner("baseline-clone", strategy="baseline"),
        "strong-miner": GeoGroundMiner("strong-miner", strategy="strong"),
    })
    return validator.run_round(n_tiles=n_tiles, seed0=seed0)


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="geoground-validator",
        description="GeoGround validator neuron. Default is a local dry "
                    "round (dry-run weights, no wallet/chain/spend); "
                    "--live queries miners on --netuid and submits "
                    "weights with the named wallet.",
    )
    add_chain_args(parser)
    parser.add_argument("--tiles", type=int, default=24)
    parser.add_argument("--seed", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=12.0,
                        help="per-query dendrite timeout, seconds (live)")
    parser.add_argument("--interval", type=float, default=0.0,
                        help="live mode: seconds between rounds "
                             "(0 = one round then exit)")
    parser.add_argument("--no-set-weights", action="store_true",
                        help="live mode: score and print, submit nothing")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if not args.live:
        result = run_local_round(n_tiles=args.tiles, seed0=args.seed)
        result.update({"mode": "dry-run", "network": args.network,
                       "netuid": args.netuid})
        print(json.dumps(result, indent=2))
        return 0
    require_live(args)  # pragma: no cover - needs SDK + operator wallet
    wallet = load_wallet(args.wallet_name, args.wallet_hotkey, args.wallet_path)
    subtensor = build_subtensor(args.network, args.chain_endpoint)
    round_no = 0
    while True:
        result = run_live_round(
            subtensor, wallet, args.netuid, n_tiles=args.tiles,
            seed0=args.seed + round_no * args.tiles, timeout=args.timeout,
            set_weights=not args.no_set_weights,
        )
        print(json.dumps(result, indent=2))
        round_no += 1
        if args.interval <= 0:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
