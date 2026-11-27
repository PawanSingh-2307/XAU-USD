"""Simulated waiting plans. Uses production reconfirmation and immutable signal evidence."""

import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace


class ReplayPlans:
    def __init__(self, expiry_hours, delay_seconds=0):
        self.lifetime = timedelta(hours=expiry_hours)
        self.delay = timedelta(seconds=delay_seconds)
        self.seen = set()
        self.waiting = {}
        self.events = []

    def record(self, key, time, state, reason):
        self.events.append(
            dict(key=key, time=time.isoformat(), state=state, reason=reason)
        )

    def offer(self, signal, time):
        evidence = [
            signal.symbol,
            signal.strategy.value,
            signal.direction.value,
            signal.entry_price,
            signal.sl_price,
            signal.tp_price,
            signal.setup_state,
        ]
        key = hashlib.sha256(
            json.dumps(evidence, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
        if key not in self.seen:
            self.seen.add(key)
            self.waiting[key] = (signal, time + self.lifetime)
            self.record(key, time, "WAITING", "qualified signal")

    def triggers(self, time, bid, ask, strategy, eligible):
        refreshed = False
        for key, (s, expiry) in list(self.waiting.items()):
            if time >= expiry:
                del self.waiting[key]
                self.record(key, time, "EXPIRED", "setup lifetime elapsed")
                continue
            if (
                time < expiry - self.lifetime + self.delay
                or not eligible
                or not (
                    ask <= s.entry_price
                    if s.direction.value == "BUY"
                    else bid >= s.entry_price
                )
            ):
                continue
            plan = SimpleNamespace(
                direction=s.direction.value,
                strategy=s.strategy.value,
                entry_price=s.entry_price,
                sl_price=s.sl_price,
                tp_price=s.tp_price,
                setup_state=s.setup_state,
            )
            if not refreshed:
                strategy.refresh_context()
                refreshed = True
            valid, reason = strategy.reconfirm_plan(plan)
            del self.waiting[key]
            self.record(key, time, "RECONFIRMED" if valid else "INVALIDATED", reason)
            if valid:
                yield key, s
