"""Live-chain wiring for GeoGround neurons (Bittensor SDK patterns).

Everything here is opt-in and duck-typed:

* Importing this module never touches the network, a wallet or a seed.
* ``build_subtensor`` / ``load_wallet`` are the only functions that
  construct real SDK objects, and they raise a clear error when the
  ``bittensor`` package is absent instead of failing obscurely.
* SDK class names changed across releases (``bt.axon`` -> ``bt.Axon``,
  ``bt.wallet`` -> ``bt.Wallet``, ``bt.subtensor`` -> ``bt.Subtensor``,
  ``bt.metagraph`` -> ``bt.Metagraph``, ``bt.dendrite`` ->
  ``bt.Dendrite``), so construction goes through :func:`sdk_class`,
  which accepts either spelling.
* :class:`MetagraphSnapshot` is a plain-data view of a metagraph
  (uids / hotkeys / axons / stakes).  It can be built from a real
  ``bt.Metagraph``, from any duck-typed object with the same fields
  (tests use fakes), or locally from miner ids for dry runs.  Miner
  blacklist/priority and validator uid/axon selection all read the
  snapshot, so the live and local paths share one code path.

No function here creates a wallet, seed phrase or account, registers
anything, or spends TAO.  ``load_wallet`` only *loads* a wallet the
operator already created with ``btcli wallet new_coldkey`` etc.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

try:  # pragma: no cover - exercised only where bittensor is installed
    import bittensor as bt

    HAS_BITTENSOR = True
except Exception:  # ImportError or a broken/partial install
    bt = None  # type: ignore[assignment]
    HAS_BITTENSOR = False

#: Networks the CLI accepts. ``test`` is the default everywhere:
#: GeoGround is a testnet-first subnet and mainnet (``finney``) must
#: be chosen explicitly by the operator, never by accident.
NETWORKS = ("test", "finney", "local", "archive")


def sdk_class(*names: str):
    """Return the first ``bt.<name>`` that exists (old/new SDK spelling)."""
    if not HAS_BITTENSOR:
        raise RuntimeError(
            "bittensor is not installed; live chain access is unavailable. "
            "Install it with: pip install -r requirements.txt "
            "(local/dry-run mode needs no install)."
        )
    for name in names:
        cls = getattr(bt, name, None)
        if cls is not None:
            return cls
    raise RuntimeError(f"bittensor SDK has none of {names}; unsupported version")


def build_subtensor(network: str = "test", endpoint: Optional[str] = None):
    """Construct a real subtensor client. No wallet, no spend.

    ``endpoint`` (a ``ws://`` URL) overrides ``network`` when given,
    matching the SDK's own precedence.
    """
    if network not in NETWORKS:
        raise ValueError(f"unknown network {network!r}; choose {NETWORKS}")
    cls = sdk_class("Subtensor", "subtensor")
    if endpoint:
        return cls(network=endpoint)
    return cls(network=network)


def load_wallet(name: str, hotkey: str = "default", path: Optional[str] = None):
    """Load an *existing* operator wallet by name/hotkey.

    Never creates one: if the wallet does not exist the SDK raises,
    and the operator creates it themselves with btcli so the seed
    phrase is only ever shown to them.
    """
    if not name:
        raise ValueError("wallet name is required for live mode (--wallet.name)")
    cls = sdk_class("Wallet", "wallet")
    kwargs: dict[str, Any] = {"name": name, "hotkey": hotkey}
    if path:
        kwargs["path"] = path
    return cls(**kwargs)


def _as_list(value: Any) -> list:
    """Normalise SDK tensors/lists (torch, numpy, plain) to a list."""
    if value is None:
        return []
    if hasattr(value, "tolist"):
        return list(value.tolist())
    return list(value)


@dataclass
class MetagraphSnapshot:
    """Plain-data metagraph: parallel lists indexed by position.

    ``uids[i]`` owns ``hotkeys[i]``, serves ``axons[i]`` and holds
    ``stakes[i]``.  Axon entries are whatever the SDK/fake provides
    (``bt.AxonInfo`` live, ``None`` locally).
    """

    netuid: Optional[int] = None
    uids: list[int] = field(default_factory=list)
    hotkeys: list[str] = field(default_factory=list)
    axons: list[Any] = field(default_factory=list)
    stakes: list[float] = field(default_factory=list)
    block: Optional[int] = None

    def __len__(self) -> int:
        return len(self.uids)

    def uid_for_hotkey(self, hotkey: str) -> Optional[int]:
        try:
            return self.uids[self.hotkeys.index(hotkey)]
        except ValueError:
            return None

    def stake_for_hotkey(self, hotkey: str) -> float:
        uid = self.uid_for_hotkey(hotkey)
        if uid is None:
            return 0.0
        return float(self.stakes[self.uids.index(uid)])

    def miner_uids(self, exclude_hotkey: Optional[str] = None) -> list[int]:
        """UIDs a validator should query (everyone except itself)."""
        return [
            uid
            for uid, hk in zip(self.uids, self.hotkeys)
            if hk != exclude_hotkey
        ]

    def axons_for(self, uids: Sequence[int]) -> list[Any]:
        pos = {uid: i for i, uid in enumerate(self.uids)}
        return [self.axons[pos[uid]] for uid in uids]

    @classmethod
    def from_metagraph(cls, metagraph: Any, netuid: Optional[int] = None):
        """Snapshot a real (or duck-typed) ``bt.Metagraph``."""
        uids = [int(u) for u in _as_list(getattr(metagraph, "uids", []))]
        hotkeys = [str(h) for h in _as_list(getattr(metagraph, "hotkeys", []))]
        axons = _as_list(getattr(metagraph, "axons", []))
        stakes = [float(s) for s in _as_list(getattr(metagraph, "S", []))]
        n = len(uids)
        # Pad defensively: a partial metagraph must not crash scoring.
        hotkeys += [""] * (n - len(hotkeys))
        axons += [None] * (n - len(axons))
        stakes += [0.0] * (n - len(stakes))
        block = getattr(metagraph, "block", None)
        return cls(
            netuid=netuid if netuid is not None else getattr(metagraph, "netuid", None),
            uids=uids, hotkeys=hotkeys[:n], axons=axons[:n],
            stakes=stakes[:n],
            block=int(block) if isinstance(block, (int, float)) else None,
        )

    @classmethod
    def local(cls, miner_ids: Sequence[str], netuid: Optional[int] = None):
        """Dry-run metagraph: uid = position, hotkey = miner id."""
        return cls(
            netuid=netuid,
            uids=list(range(len(miner_ids))),
            hotkeys=list(miner_ids),
            axons=[None] * len(miner_ids),
            stakes=[0.0] * len(miner_ids),
        )


def sync_metagraph(subtensor: Any, netuid: int) -> MetagraphSnapshot:
    """Fetch + sync the live metagraph for ``netuid`` and snapshot it.

    Prefers ``subtensor.metagraph(netuid)`` (current SDK); falls back
    to constructing ``bt.Metagraph`` directly (older SDK).
    """
    metagraph = None
    getter = getattr(subtensor, "metagraph", None)
    if callable(getter):
        metagraph = getter(netuid)
    if metagraph is None:  # pragma: no cover - old SDK only
        metagraph = sdk_class("Metagraph", "metagraph")(
            netuid=netuid, subtensor=subtensor
        )
    sync = getattr(metagraph, "sync", None)
    if callable(sync):
        try:
            sync(subtensor=subtensor)
        except TypeError:
            sync()
    return MetagraphSnapshot.from_metagraph(metagraph, netuid=netuid)


def add_chain_args(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Shared miner/validator CLI flags (subnet-template conventions).

    Flag names follow the Bittensor subnet template (``--netuid``,
    ``--subtensor.network``, ``--wallet.name`` ...) with short aliases
    (``--network``) for convenience.  Live mode is never the default:
    without ``--live`` a neuron runs a local dry round and touches no
    wallet, chain or TAO.
    """
    parser.add_argument("--netuid", type=int, default=None,
                        help="subnet netuid (required with --live; "
                             "GeoGround testnet NetUID is pending)")
    parser.add_argument("--network", "--subtensor.network", dest="network",
                        default="test", choices=NETWORKS,
                        help="chain network (default: test)")
    parser.add_argument("--subtensor.chain_endpoint", dest="chain_endpoint",
                        default=None, help="ws:// endpoint overriding --network")
    parser.add_argument("--wallet.name", dest="wallet_name", default=None,
                        help="existing btcli wallet name (live mode only)")
    parser.add_argument("--wallet.hotkey", dest="wallet_hotkey",
                        default="default", help="hotkey name (default: default)")
    parser.add_argument("--wallet.path", dest="wallet_path", default=None,
                        help="wallet directory (SDK default if unset)")
    parser.add_argument("--live", action="store_true",
                        help="connect to chain with the named wallet; "
                             "default is a local dry run that spends nothing")
    return parser


def require_live(args: argparse.Namespace) -> None:
    """Fail fast with an actionable message before any live wiring."""
    if not HAS_BITTENSOR:
        raise SystemExit(
            "--live needs the bittensor package: pip install -r requirements.txt"
        )
    if args.netuid is None:
        raise SystemExit("--live needs --netuid (GeoGround testnet NetUID pending)")
    if not args.wallet_name:
        raise SystemExit(
            "--live needs --wallet.name naming an existing btcli wallet; "
            "this program never creates a wallet or seed"
        )


__all__ = [
    "HAS_BITTENSOR", "NETWORKS", "MetagraphSnapshot", "add_chain_args",
    "build_subtensor", "load_wallet", "require_live", "sdk_class",
    "sync_metagraph",
]
