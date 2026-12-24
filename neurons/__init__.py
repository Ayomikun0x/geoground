"""GeoGround neurons: Bittensor-style miner/validator, local-first.

Import-safe with or without bittensor installed. No wallet, seed,
signup or spend is created anywhere in this package; live chain calls
require a caller-supplied wallet/subtensor and explicit opt-in.

Exports are lazy (PEP 562) so ``python3 -m neurons.miner`` /
``-m neurons.validator`` run without double-import warnings.
"""
import importlib

_EXPORTS = {
    "GeoGroundSynapse": ".synapse",
    "HAS_BITTENSOR": ".synapse",
    "GeoGroundMiner": ".miner",
    "LocalAxon": ".miner",
    "GeoGroundValidator": ".validator",
    "LocalDendrite": ".validator",
    "WeightSetter": ".validator",
    "LiveDendrite": ".validator",
    "run_local_round": ".validator",
    "run_live_round": ".validator",
    "MetagraphSnapshot": ".chain",
    "sync_metagraph": ".chain",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    if name in _EXPORTS:
        return getattr(importlib.import_module(_EXPORTS[name], __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(__all__)
