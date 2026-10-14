"""Decides what kind of moment each song ending gets, following station.FORMAT_MIX."""

import random

from rj import station


class FormatClock:
    """A shuffle bag: fill it with the mix (e.g. 2 straight, 2 IDs, 3 talk breaks, 3 drop-ins),
    draw in random order, refill when empty. Exact proportions over every 10 songs, no long streaks."""

    def __init__(self, mix: dict[str, int] | None = None):
        self.mix = mix or station.FORMAT_MIX
        self.bag: list[str] = []

    def next(self) -> str:
        if not self.bag:
            self.bag = [kind for kind, count in self.mix.items() for _ in range(count)]
            random.shuffle(self.bag)
        return self.bag.pop()
