import asyncio
import time

import pytest

from renai.utils.rate_limiter import AsyncRateLimiter


class TestAsyncRateLimiterInit:
    def test_delay_calculated_from_rpm(self):
        rl = AsyncRateLimiter(rpm=120)
        assert rl.delay == 0.5

    def test_delay_for_60_rpm(self):
        rl = AsyncRateLimiter(rpm=60)
        assert rl.delay == 1.0

    def test_zero_rpm_disables_limiting(self):
        rl = AsyncRateLimiter(rpm=0)
        assert rl.delay == 0
        assert rl.rpm == 0

    def test_negative_rpm_disables_limiting(self):
        rl = AsyncRateLimiter(rpm=-5)
        assert rl.delay == 0

    def test_repr(self):
        rl = AsyncRateLimiter(rpm=120)
        assert "rpm=120" in repr(rl)
        assert "delay=0.500s" in repr(rl)


class TestAsyncRateLimiterAcquire:
    @pytest.mark.asyncio
    async def test_first_acquire_does_not_wait(self):
        rl = AsyncRateLimiter(rpm=60)
        start = time.perf_counter()
        await rl.acquire()
        elapsed = time.perf_counter() - start
        # A not-yet-limited acquire takes ~0s; 0.5s leaves CI scheduling
        # headroom while still failing any real 1s rate-limit wait.
        assert elapsed < 0.5

    @pytest.mark.asyncio
    async def test_second_acquire_waits_for_delay(self):
        rl = AsyncRateLimiter(rpm=60)
        await rl.acquire()
        start = time.perf_counter()
        await rl.acquire()
        elapsed = time.perf_counter() - start
        assert elapsed >= 0.9
        # Generous ceiling: overloaded runners can oversleep the 1s wait by
        # hundreds of ms; the lower bound is what this test is about.
        assert elapsed < 3.5

    @pytest.mark.asyncio
    async def test_zero_rpm_acquire_returns_immediately(self):
        rl = AsyncRateLimiter(rpm=0)
        start = time.perf_counter()
        await rl.acquire()
        await rl.acquire()
        elapsed = time.perf_counter() - start
        assert elapsed < 0.5

    @pytest.mark.asyncio
    async def test_concurrent_acquires_are_serialized(self):
        rl = AsyncRateLimiter(rpm=60)
        start = time.perf_counter()
        await asyncio.gather(rl.acquire(), rl.acquire(), rl.acquire())
        elapsed = time.perf_counter() - start
        # Two serialized ~1s waits: each wait tops the 1-token bucket back to
        # full and asyncio.sleep is at-least, so the total is ~2.0s regardless
        # of loop scheduling skew between acquires.
        assert elapsed >= 1.8
        # Generous ceiling: overloaded CI runners can oversleep each
        # asyncio.sleep by hundreds of ms. Still far above the unserialized
        # (~0s) and single-wait (~1s) regressions this bound exists to catch.
        assert elapsed < 3.5

    @pytest.mark.asyncio
    async def test_acquire_after_delay_does_not_wait(self):
        # rpm=60 (1s delay) so the "did not wait" ceiling has absolute scheduler
        # headroom: with tiny delays (rpm=600) any meaningful ceiling sits within
        # ~50ms of real event-loop jitter on loaded CI.
        rl = AsyncRateLimiter(rpm=60)
        await rl.acquire()
        # One full delay plus slack guarantees the bucket is refilled to full.
        await asyncio.sleep(rl.delay + 0.1)
        start = time.perf_counter()
        await rl.acquire()
        elapsed = time.perf_counter() - start
        # A not-yet-refilled bucket would still wait ~0.9s here; an immediate
        # acquire takes ~0s. 0.5s fails any full-delay wait while tolerating
        # CI scheduling jitter.
        assert elapsed < 0.5

    @pytest.mark.asyncio
    async def test_token_bucket_burst_capacity(self):
        rl = AsyncRateLimiter(rpm=60, capacity=2)
        start = time.perf_counter()
        await rl.acquire()
        await rl.acquire()
        burst_elapsed = time.perf_counter() - start
        # Two tokens are available immediately; 0.5s tolerates CI jitter while
        # still failing a wait for a refill.
        assert burst_elapsed < 0.5

        start_third = time.perf_counter()
        await rl.acquire()
        third_elapsed = time.perf_counter() - start_third
        assert third_elapsed >= 0.9
