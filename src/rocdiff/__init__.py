"""rocdiff: semantic diff and golden snapshots for RO-Crates."""

from .core import CrateData, RocdiffError, compare_crates, load_crate, make_snapshot

__version__ = "0.1.0"

__all__ = [
    "CrateData",
    "RocdiffError",
    "__version__",
    "compare_crates",
    "load_crate",
    "make_snapshot",
]
