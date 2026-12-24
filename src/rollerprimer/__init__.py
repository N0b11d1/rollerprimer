"""RollerPrimer: primes each tool of a Snapmaker U1 on the printer's own roller instead of a prime tower."""
from .version import VERSION as __version__  # noqa: F401

try:
    import orca  # noqa: F401  only exists inside OrcaSlicer
except ImportError:
    pass
else:
    from .plugin import RollerPrimerPlugin  # noqa: F401
