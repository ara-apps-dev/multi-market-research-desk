"""Track B Stage 8 — forward-only market data collection (terisolasi).

Data forward disimpan di ``data/forward/`` dan tidak pernah menimpa dataset
development/holdout Stage 4. Tidak ada order execution di paket ini.
"""

from __future__ import annotations

__version__ = "stage8-1.0"
__all__ = ["__version__"]
