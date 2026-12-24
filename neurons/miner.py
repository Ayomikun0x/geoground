"""GeoGround miner neuron: axon + forward/blacklist/priority, CLI entrypoint.

Import-safe without bittensor: ``build_axon()`` returns a ``LocalAxon``
that mimics the bt.axon attach/serve/start/stop surface in-process.
With bittensor installed AND an explicit wallet object supplied by the
caller, it builds a real ``bt.axon``. This module never creates a
wallet, seed phrase, account or any on-chain state.

Strategies wrap protocol.py: ``strong`` (reference good miner),
``baseline`` (the free bar; earns zero by design), or any callable
``view_dict -> mask`` for plugging in a real extraction model later.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Callable, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from protocol import baseline_miner, strong_miner  # noqa: E402

try:
    from .chain import (
        MetagraphSnapshot, add_chain_args, build_subtensor, load_wallet,
        require_live, sdk_class, sync_metagraph,
    )
    from .synapse import GeoGroundSynapse, HAS_BITTENSOR, bt
except ImportError:  # run as a loose script inside neurons/
    from chain import (  # type: ignore
        MetagraphSnapshot, add_chain_args, build_subtensor, load_wallet,
        require_live, sdk_class, sync_metagraph,
    )
    from synapse import GeoGroundSynapse, HAS_BITTENSOR, bt  # type: ignore

Mask = list[list[int]]
Strategy = Callable[[dict], Mask]

STRATEGIES: dict[str, Strategy] = {
    "strong": strong_miner,
    "baseline": baseline_miner,
}


class LocalAxon:
    """In-process stand-in for bt.axon (same attach/serve lifecycle)."""

    def __init__(self, miner_id: str = ""):
        self.miner_id = miner_id
        self.forward_fn: Optional[Callable] = None
        self.blacklist_fn: Optional[Callable] = None
        self.priority_fn: Optional[Callable] = None
        self.served_netuid: Optional[int] = None
        self.running = False

    def attach(self, forward_fn=None, blacklist_fn=None, priority_fn=None):
        self.forward_fn = forward_fn or self.forward_fn
        self.blacklist_fn = blacklist_fn or self.blacklist_fn
        self.priority_fn = priority_fn or self.priority_fn
        return self

    def serve(self, netuid: Optional[int] = None, subtensor=None):
        # Local stub: record intent only, touch no chain.
        self.served_netuid = netuid
        return self

    def start(self):
        self.running = True
        return self

    def stop(self):
        self.running = False
        return self

    def handle(self, synapse: GeoGroundSynapse) -> GeoGroundSynapse:
        """Dispatch one query the way a live axon would."""
        if self.blacklist_fn is not None:
            blocked, reason = self.blacklist_fn(synapse)
            if blocked:
                raise PermissionError(f"blacklisted: {reason}")
        if self.forward_fn is None:
            raise RuntimeError("axon has no forward_fn attached")
        return self.forward_fn(synapse)


class GeoGroundMiner:
    """Miner neuron. ``forward`` is the axon handler; the rest is the
    standard Bittensor neuron surface (blacklist/priority/build_axon)."""

    def __init__(
        self,
        miner_id: str = "strong-miner",
        strategy: str | Strategy = "strong",
        wallet=None,  # caller-supplied only; never created here
        metagraph: Optional[MetagraphSnapshot] = None,
    ):
        self.miner_id = miner_id
        if isinstance(strategy, str):
            if strategy not in STRATEGIES:
                raise ValueError(
                    f"unknown strategy {strategy!r}; choose {sorted(STRATEGIES)} "
                    "or pass a callable view->mask"
                )
            self.strategy: Strategy = STRATEGIES[strategy]
            self.strategy_name = strategy
        else:
            self.strategy = strategy
            self.strategy_name = getattr(strategy, "__name__", "callable")
        self.wallet = wallet
        self.metagraph = metagraph
        self.axon = None
        self.queries_served = 0

    # -- axon handlers -------------------------------------------------
    def forward(self, synapse: GeoGroundSynapse) -> GeoGroundSynapse:
        synapse.validate()
        start = time.perf_counter()
        mask = self.strategy(synapse.miner_view())
        synapse.mask = [row[:] for row in mask]
        synapse.miner_id = self.miner_id
        synapse.process_time_ms = round((time.perf_counter() - start) * 1000, 3)
        synapse.validate()  # response mask must match tile shape, 0/1
        self.queries_served += 1
        return synapse

    def _caller_hotkey(self, synapse: GeoGroundSynapse) -> Optional[str]:
        """Hotkey of the querying dendrite, when the SDK provides it."""
        dendrite = getattr(synapse, "dendrite", None)
        return getattr(dendrite, "hotkey", None) if dendrite else None

    def blacklist(self, synapse: GeoGroundSynapse) -> tuple[bool, str]:
        """Reject malformed queries and, when a metagraph is known,
        callers whose hotkey is not registered on the subnet.

        Locally (no metagraph / no caller hotkey) shape is the gate,
        so dry runs and tests behave exactly as before.
        """
        try:
            synapse.validate()
        except ValueError as exc:
            return True, f"malformed synapse: {exc}"
        hotkey = self._caller_hotkey(synapse)
        if self.metagraph is not None and hotkey:
            if self.metagraph.uid_for_hotkey(hotkey) is None:
                return True, "caller hotkey not registered on subnet"
        return False, ""

    def priority(self, synapse: GeoGroundSynapse) -> float:
        """Caller stake from the metagraph (subnet-template pattern);
        flat 0.0 locally where no stake exists."""
        hotkey = self._caller_hotkey(synapse)
        if self.metagraph is not None and hotkey:
            return self.metagraph.stake_for_hotkey(hotkey)
        return 0.0

    # -- wiring ---------------------------------------------------------
    def build_axon(self, netuid: Optional[int] = None, subtensor=None,
                   port: Optional[int] = None):
        """Real bt.Axon only if bittensor is installed and the caller
        supplied a wallet; otherwise the local stub. Serving on-chain
        (``axon.serve``) happens only when both ``netuid`` and a
        ``subtensor`` are passed explicitly. Never creates a
        wallet/seed and never registers or spends by itself."""
        if HAS_BITTENSOR and self.wallet is not None:  # pragma: no cover
            axon_cls = sdk_class("Axon", "axon")
            kwargs = {"wallet": self.wallet}
            if port is not None:
                kwargs["port"] = port
            axon = axon_cls(**kwargs)
            axon.attach(
                forward_fn=self.forward,
                blacklist_fn=self.blacklist,
                priority_fn=self.priority,
            )
            if netuid is not None and subtensor is not None:
                axon.serve(netuid=netuid, subtensor=subtensor)
            self.axon = axon
            return axon
        axon = LocalAxon(miner_id=self.miner_id).attach(
            forward_fn=self.forward,
            blacklist_fn=self.blacklist,
            priority_fn=self.priority,
        )
        axon.serve(netuid=netuid, subtensor=subtensor)
        self.axon = axon
        return axon


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="geoground-miner",
        description="GeoGround miner neuron. Default is a local dry run "
                    "(no wallet, no chain, no spend); --live serves a real "
                    "axon on the named network/netuid.",
    )
    add_chain_args(parser)
    parser.add_argument("--miner-id", default="strong-miner")
    parser.add_argument("--strategy", default="strong",
                        choices=sorted(STRATEGIES),
                        help="extraction strategy (default: strong)")
    parser.add_argument("--axon.port", dest="axon_port", type=int, default=None,
                        help="axon listen port (live mode; SDK default if unset)")
    parser.add_argument("--sync-interval", type=float, default=60.0,
                        help="seconds between metagraph syncs in live mode")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    miner = GeoGroundMiner(miner_id=args.miner_id, strategy=args.strategy)
    if not args.live:
        from protocol import make_synthetic_tile

        axon = miner.build_axon(netuid=args.netuid).start()
        resp = axon.handle(GeoGroundSynapse.from_tile(make_synthetic_tile(1000)))
        axon.stop()
        print(json.dumps({
            "mode": "dry-run", "network": args.network, "netuid": args.netuid,
            "miner_id": resp.miner_id, "tile_id": resp.tile_id,
            "mask": [resp.height, resp.width],
            "building_px": sum(sum(r) for r in (resp.mask or [])),
            "process_time_ms": resp.process_time_ms,
            "bittensor_installed": HAS_BITTENSOR,
            "note": "no wallet/chain touched; pass --live --netuid N "
                    "--wallet.name NAME to serve on chain",
        }, indent=2))
        return 0
    require_live(args)  # pragma: no cover - needs SDK + operator wallet
    wallet = load_wallet(args.wallet_name, args.wallet_hotkey, args.wallet_path)
    subtensor = build_subtensor(args.network, args.chain_endpoint)
    miner.wallet = wallet
    miner.metagraph = sync_metagraph(subtensor, args.netuid)
    uid = miner.metagraph.uid_for_hotkey(wallet.hotkey.ss58_address)
    if uid is None:
        raise SystemExit(
            "miner hotkey is not registered on this netuid; register it "
            "yourself with btcli (this program never spends TAO)"
        )
    axon = miner.build_axon(netuid=args.netuid, subtensor=subtensor,
                            port=args.axon_port)
    axon.start()
    print(f"serving miner uid={uid} netuid={args.netuid} "
          f"network={args.network}; Ctrl-C to stop")
    try:
        while True:
            time.sleep(args.sync_interval)
            miner.metagraph = sync_metagraph(subtensor, args.netuid)
    except KeyboardInterrupt:
        pass
    finally:
        axon.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
