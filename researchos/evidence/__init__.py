"""Evidence tools shared by reading and comparison."""

from .citations import check_refs, locate, supported
from .retrieval import passages

__all__ = ["check_refs", "locate", "passages", "supported"]
