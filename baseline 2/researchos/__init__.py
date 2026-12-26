"""ResearchOS experiments."""

from pathlib import Path
from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

# Source checkouts share the client and evaluation helpers. Wheels include both.
project = Path(__file__).resolve().parent.parent
if project.name == "baseline 2":
    __path__.append(str(project.parent / "baseline 1" / "researchos"))
