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


class Lengths:
    """How long each break may be. Code decides what's allowed (drop-ins are never more than short; one long
    break in station.LONG_EVERY handovers; after station.SHORT_RUN_MAX short talk breaks, a longer one); the
    director picks from that, or pick() does when it's off."""

    def __init__(self):
        self.since_long = station.LONG_EVERY  # handovers since the last long break (a long one may come first)
        self.short_run = 0  # talk breaks in a row that were one-liners or short

    def allowed(self, kind: str) -> list[str]:
        if kind == "drop_in":
            return list(station.DROP_IN_LENGTHS)
        if kind != "talk_break":
            return []
        allowed = [k for k in station.LENGTHS if k != "long" or self.since_long >= station.LONG_EVERY]
        if self.short_run >= station.SHORT_RUN_MAX:
            allowed = [k for k in allowed if k in ("standard", "long")]
        return allowed

    def longer_due(self) -> bool:
        """The next talk break must be standard or long (a run of short ones)."""
        return self.short_run >= station.SHORT_RUN_MAX

    def fit(self, kind: str, length: str | None) -> str | None:
        """[length] if it's allowed for [kind], else the nearest allowed one below it (None if [kind] has no talk)."""
        allowed = self.allowed(kind)
        if not allowed:
            return None
        order = list(station.LENGTHS)
        if length not in order:
            return "short" if "short" in allowed else allowed[0]
        for k in reversed(order[:order.index(length) + 1]):
            if k in allowed:
                return k
        return allowed[0]

    def pick(self, kind: str) -> str | None:
        """A weighted random length for [kind] (format clock mode, no director)."""
        allowed = self.allowed(kind)
        if not allowed:
            return None
        weights = station.LENGTH_WEIGHTS[kind]
        return random.choices(allowed, [weights.get(k, 0) for k in allowed])[0]

    def note(self, length: str | None, kind: str | None = None) -> None:
        """Count one handover with this length (None = no talk); [kind]: what it was."""
        self.since_long = 0 if length == "long" else self.since_long + 1
        if kind == "talk_break":
            self.short_run = 0 if length in ("standard", "long") else self.short_run + 1
