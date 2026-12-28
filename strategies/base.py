"""Kontrak dasar strategi."""

from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class BaseStrategy(ABC):
    """Strategi menghasilkan sinyal entry/exit pada close bar.

    Engine mengeksekusi sinyal pada open bar berikutnya, sehingga strategi
    tidak boleh memakai data masa depan.
    """

    name: str = "base"

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Kembalikan DataFrame berisi indikator + kolom bool
        `entry_signal` dan `exit_signal`."""
        raise NotImplementedError
