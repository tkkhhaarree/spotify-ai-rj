"""Decides what kind of moment each song ending gets, following station.FORMAT_MIX."""

import random

from rj import station


class FormatClock:
    """A shuffle bag: fill it with the mix (e.g. 2 straight, 2 IDs, 3 talk breaks, 3 drop-ins),
    draw in random order, refill when empty. Exact proportions over every 10 songs, no long streaks."""

    def __init__(self, mix: dict[str, int] | None = None):
        self.mix = mix or station.FORMAT_MIX
        self.bag: list[str] = []

    def _refill(self) -> None:
        if not self.bag:
            self.bag = [kind for kind, count in self.mix.items() for _ in range(count)]
            random.shuffle(self.bag)

    def next(self) -> str:
        self._refill()
        return self.bag.pop()

    def remaining(self) -> dict[str, int]:
        """What's left in this round (a fresh round if it's used up), e.g. {"straight": 1, "drop_in": 2, ...}."""
        self._refill()
        return {kind: self.bag.count(kind) for kind in self.mix}

    def take(self, kind: str) -> None:
        """Use up one [kind] from this round (program director mode). Not in the round = borrowed: nothing used."""
        self._refill()
        if kind in self.bag:
            self.bag.remove(kind)
