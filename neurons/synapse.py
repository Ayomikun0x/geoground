"""GeoGround synapse: the validator -> miner -> validator message.

Bittensor-style, import-safe without bittensor installed:

* If ``bittensor`` is importable, ``GeoGroundSynapse`` subclasses
  ``bt.Synapse`` (pydantic) exactly as a subnet template would.
* Otherwise it is a plain ``dataclass`` with the same fields and API,
  so the whole local round, tests and demo run with zero installs.

Leakage invariant: the synapse carries tile *features* only. There is
deliberately no ``hidden_truth`` / ``public_label`` field, and
``from_dict`` rejects those keys outright, so ground truth cannot ride
along to a miner even by accident. ``commitment`` is the SHA-256 hash
of the hidden truth (see ``protocol.Tile.commitment``): it lets miners
verify afterwards that the validator did not move the goalposts,
without revealing the truth itself.

No wallet, seed, signup or spend anywhere in this package.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

try:  # pragma: no cover - exercised only where bittensor is installed
    import bittensor as bt

    HAS_BITTENSOR = True
except Exception:  # ImportError or a broken/partial install
    bt = None  # type: ignore[assignment]
    HAS_BITTENSOR = False

Mask = list[list[int]]

_FORBIDDEN_KEYS = {"hidden_truth", "public_label", "truth", "label"}


def _check_mask(name: str, mask: Any, height: int, width: int) -> None:
    if not isinstance(mask, list) or len(mask) != height:
        raise ValueError(f"{name}: expected {height} rows")
    for row in mask:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError(f"{name}: expected {width} columns per row")
        for v in row:
            if v not in (0, 1):
                raise ValueError(f"{name}: cells must be 0/1, got {v!r}")


class _SynapseMixin:
    """Shared behaviour for both the bt.Synapse and dataclass variants."""

    tile_id: str
    features: Mask
    height: int
    width: int
    commitment: str
    mask: Optional[Mask]
    miner_id: Optional[str]
    process_time_ms: Optional[float]

    def validate(self) -> "GeoGroundSynapse":
        """Raise ValueError on any shape/value violation; return self."""
        if not self.tile_id:
            raise ValueError("tile_id must be non-empty")
        if self.height <= 0 or self.width <= 0:
            raise ValueError("height/width must be positive")
        _check_mask("features", self.features, self.height, self.width)
        if self.mask is not None:
            _check_mask("mask", self.mask, self.height, self.width)
        return self

    def miner_view(self) -> dict:
        """The dict shape protocol.py miners already consume."""
        return {
            "tile_id": self.tile_id,
            "features": self.features,
            "height": self.height,
            "width": self.width,
        }

    def to_dict(self) -> dict:
        return {
            "tile_id": self.tile_id,
            "features": [row[:] for row in self.features],
            "height": self.height,
            "width": self.width,
            "commitment": self.commitment,
            "mask": [row[:] for row in self.mask] if self.mask is not None else None,
            "miner_id": self.miner_id,
            "process_time_ms": self.process_time_ms,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GeoGroundSynapse":
        leaked = _FORBIDDEN_KEYS & set(data)
        if leaked:
            raise ValueError(
                f"refusing synapse payload with ground-truth keys: {sorted(leaked)}"
            )
        allowed = {
            "tile_id", "features", "height", "width",
            "commitment", "mask", "miner_id", "process_time_ms",
        }
        kwargs = {k: v for k, v in data.items() if k in allowed}
        # height/width may be omitted if features carry the shape
        if "height" not in kwargs:
            kwargs["height"] = len(kwargs["features"])
        if "width" not in kwargs:
            kwargs["width"] = len(kwargs["features"][0]) if kwargs["features"] else 0
        return cls(**kwargs).validate()

    @classmethod
    def from_tile(cls, tile: Any) -> "GeoGroundSynapse":
        """Build a query synapse from a protocol.Tile (validator side).

        Only the miner view + truth commitment cross the wire.
        """
        view = tile.miner_view()
        return cls(
            tile_id=view["tile_id"],
            features=[row[:] for row in view["features"]],
            height=view["height"],
            width=view["width"],
            commitment=tile.commitment(),
        ).validate()

    def copy(self) -> "GeoGroundSynapse":
        """Deep copy, so each miner answers its own synapse instance."""
        return type(self).from_dict(self.to_dict())


if HAS_BITTENSOR:  # pragma: no cover - needs a real bittensor install
    from pydantic import Field as _Field  # bt.Synapse is a pydantic model

    class GeoGroundSynapse(_SynapseMixin, bt.Synapse):  # type: ignore[misc, valid-type]
        """Subnet synapse (live variant). Request fields are set by the
        validator; ``mask``/``miner_id``/``process_time_ms`` are filled
        in by the miner's forward function."""

        tile_id: str = ""
        # default_factory, not a shared []: pydantic v1/v2 both honour it
        features: Mask = _Field(default_factory=list)
        height: int = 0
        width: int = 0
        commitment: str = ""
        mask: Optional[Mask] = None
        miner_id: Optional[str] = None
        process_time_ms: Optional[float] = None

else:

    @dataclass
    class GeoGroundSynapse(_SynapseMixin):  # type: ignore[no-redef]
        """Subnet synapse (local dataclass variant, same fields/API)."""

        tile_id: str = ""
        features: Mask = field(default_factory=list)
        height: int = 0
        width: int = 0
        commitment: str = ""
        mask: Optional[Mask] = None
        miner_id: Optional[str] = None
        process_time_ms: Optional[float] = None


__all__ = ["GeoGroundSynapse", "HAS_BITTENSOR", "bt", "Mask"]
