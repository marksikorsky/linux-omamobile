# SPDX-License-Identifier: GPL-2.0-only
"""Decide when a locked Komodo may enter maintenance sleep. Times in seconds."""
from dataclasses import dataclass

WAIT = 120
ONLINE = 25
QUIET = 15


@dataclass
class Idle:
    delay: int = WAIT
    observed_on: bool = False
    off_since: float | None = None
    quiet_since: float | None = None
    earliest: float = 0
    baseline: tuple | None = None

    def observe(self, now, screen, eligible, traffic, input_mark):
        if screen == "On":
            self.observed_on = True
            self.off_since = self.quiet_since = self.baseline = None
            return False
        if screen != "Off" or not self.observed_on or not eligible:
            self.off_since = self.quiet_since = self.baseline = None
            return False
        if self.baseline is None or self.baseline[0] != input_mark:
            self.off_since = self.quiet_since = now
            self.baseline = (input_mark, traffic)
            return False
        then = self.baseline[1]
        if len(then) != len(traffic) or any(a < b or a - b > 16384
                                            for a, b in zip(traffic, then)):
            self.quiet_since = now
            self.baseline = (input_mark, traffic)
            return False
        return (now >= self.earliest and now - self.off_since >= self.delay
                and now - self.quiet_since >= QUIET)

    def resumed(self, now, again):
        self.observed_on = again
        self.earliest = now + ONLINE
        self.off_since = now - self.delay if again else None
        self.quiet_since = now if again else None
        if not again:
            self.baseline = None

    def postponed(self, now):
        self.earliest = now + 60
        self.quiet_since = now


def allow_next(position, seconds, elapsed, alarm, idle):
    # Restrict longer periods without network to known RTC wakes. A CP,
    # button or ambiguous wake always hands control back to the OS.
    return (position < 3 and seconds in (18, 45)
            and seconds - 3 <= elapsed <= seconds + 3 and alarm and idle)
