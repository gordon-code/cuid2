from __future__ import annotations

import copy
import multiprocessing
import os
import pickle
import random
import re
import subprocess
import sys
import threading
import time
from decimal import Decimal
from enum import IntEnum
from fractions import Fraction
from functools import partial
from random import SystemRandom
from timeit import repeat
from typing import TYPE_CHECKING

import pytest

import cuid2.generator
from cuid2 import (
    BIG_LENGTH,
    DEFAULT_LENGTH,
    INITIAL_COUNT_MAX,
    MIN_LENGTH,
    Cuid,
    create_id,
    cuid_wrapper,
    is_cuid,
    utils,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess
    from typing import Any
    from unittest.mock import Mock


class _NotifyingLock:
    def __init__(self: _NotifyingLock, inner: threading.RLock, on_enter: Callable[[], None]) -> None:
        self._inner = inner
        self._on_enter = on_enter

    def __enter__(self: _NotifyingLock) -> bool:
        self._on_enter()
        return self._inner.acquire()

    def __exit__(self: _NotifyingLock, *_args: object) -> None:
        self._inner.release()


def _track_random_locks(monkeypatch: pytest.MonkeyPatch, on_enter: Callable[[], None]) -> None:
    real_random_lock = cuid2.generator._random_lock
    wrapped_locks: dict[int, _NotifyingLock] = {}

    def tracked_random_lock(pid: int, random_generator: random.Random) -> _NotifyingLock:
        lock = real_random_lock(pid, random_generator)
        return wrapped_locks.setdefault(id(lock), _NotifyingLock(lock, on_enter))

    monkeypatch.setattr(cuid2.generator, "_random_lock", tracked_random_lock)


class TestCuid:
    #  Tests execution time to ensure that time complexity doesn't increase.
    @pytest.mark.slow
    def test_generate_performance(self: TestCuid) -> None:
        timing_result = repeat(
            stmt="cuid.generate()",
            setup="from cuid2 import Cuid; cuid = Cuid()",
            repeat=10,
            number=50_000,
        )
        # 50k iterations of cuid.generate() should take less than 0.7 seconds
        assert min(timing_result) < 0.7

    #  Tests that a cold `import cuid2` stays fast (best of 5 fresh interpreters).
    def test_import_time(self: TestCuid) -> None:
        pattern = re.compile(r"^import time:\s+\d+ \|\s+(\d+) \| cuid2$", re.MULTILINE)
        cumulative_us: list[int] = []
        for _ in range(5):
            stderr = subprocess.run(
                [sys.executable, "-I", "-X", "importtime", "-c", "import cuid2"],
                capture_output=True,
                text=True,
                check=True,
            ).stderr
            match = pattern.search(stderr)
            assert match is not None, stderr
            cumulative_us.append(int(match.group(1)))
        # A cold `import cuid2` (including its standard library imports) should take less than 15 ms locally. Shared
        # CI runners (CI=true) are slower and noisier: 25 ms on Linux, or 45 ms on macOS and Windows, whose runners
        # load modules up to about twice as slowly.
        if os.environ.get("CI", "").lower() == "true":
            limit_us = 25_000 if sys.platform.startswith("linux") else 45_000
        else:
            limit_us = 15_000
        assert min(cumulative_us) < limit_us

    #  Tests that generate() returns a string of length DEFAULT_LENGTH.
    def test_generate_default_length(self: TestCuid) -> None:
        cuid = Cuid()
        assert len(cuid.generate()) == DEFAULT_LENGTH

    #  Tests that generate() returns a string starting with a letter.
    def test_generate_starts_with_letter(self: TestCuid) -> None:
        cuid = Cuid()
        assert cuid.generate()[0].isalpha()

    #  Tests that generate() works when length parameter is None.
    def test_generate_length_none(self: TestCuid) -> None:
        cuid = Cuid(length=10)
        assert len(cuid.generate(length=None)) == 10

    #  Tests that Cuid and generate() raise ValueError when length is greater than BIG_LENGTH (32).
    @pytest.mark.parametrize("invalid_length", [BIG_LENGTH + 1, 50, 98, 99, 100])
    def test_generate_length_above_maximum(self: TestCuid, invalid_length: int) -> None:
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            Cuid(length=invalid_length)
        cuid = Cuid()
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            cuid.generate(length=invalid_length)

    #  Tests that Cuid and generate() raise ValueError when length is less than 2 or a boolean.
    @pytest.mark.parametrize("invalid_length", [1, 0, -1, -5, True, False])
    def test_generate_length_below_minimum(self: TestCuid, invalid_length: int) -> None:
        with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
            Cuid(length=invalid_length)
        cuid = Cuid()
        with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
            cuid.generate(length=invalid_length)

    #  Tests that Cuid, generate(), create_id() and cuid_wrapper() raise TypeError for non-integer lengths.
    @pytest.mark.parametrize(
        "invalid_length",
        [10.0, 2.5, float("nan"), Decimal(10), Fraction(5), "10", [10]],
        ids=["float", "fractional-float", "nan", "decimal", "fraction", "str", "list"],
    )
    def test_generate_non_integer_length(self: TestCuid, invalid_length: Any) -> None:  # noqa: ANN401
        with pytest.raises(TypeError):
            Cuid(length=invalid_length)
        with pytest.raises(TypeError):
            Cuid().generate(length=invalid_length)
        with pytest.raises(TypeError):
            create_id(length=invalid_length)
        with pytest.raises(TypeError):
            cuid_wrapper(length=invalid_length)

    #  Tests that integer-like lengths (IntEnum and pure __index__ objects) are accepted and normalized to int.
    def test_generate_integer_like_length(self: TestCuid) -> None:
        class Size(IntEnum):
            SHORT = 10

        class _IndexOnly:
            def __init__(self: _IndexOnly, value: int) -> None:
                self._value = value

            def __index__(self: _IndexOnly) -> int:
                return self._value

        index_ten: Any = _IndexOnly(10)
        cuid_enum = Cuid(length=Size.SHORT)
        cuid_index = Cuid(length=index_ten)
        assert type(cuid_enum._length) is int
        assert type(cuid_index._length) is int
        assert len(cuid_enum.generate()) == Size.SHORT
        assert len(cuid_index.generate()) == 10
        assert len(Cuid().generate(length=Size.SHORT)) == Size.SHORT
        assert len(Cuid().generate(length=index_ten)) == 10
        assert len(create_id(length=Size.SHORT)) == Size.SHORT
        assert len(create_id(length=index_ten)) == 10

        wrapped_enum = cuid_wrapper(length=Size.SHORT)
        assert isinstance(wrapped_enum, partial)
        assert type(wrapped_enum.keywords["length"]) is int
        assert len(wrapped_enum()) == Size.SHORT

        wrapped_index = cuid_wrapper(length=index_ten)
        assert isinstance(wrapped_index, partial)
        assert type(wrapped_index.keywords["length"]) is int
        assert len(wrapped_index()) == 10

        cuid = Cuid()
        for raw in (1, 0, -1):
            bad_low: Any = _IndexOnly(raw)
            with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
                Cuid(length=bad_low)
            with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
                cuid.generate(length=bad_low)
            with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
                create_id(length=bad_low)
            with pytest.raises(ValueError, match=r"Length must be at least 2 characters\."):
                cuid_wrapper(length=bad_low)

        bad_high: Any = _IndexOnly(BIG_LENGTH + 1)
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            Cuid(length=bad_high)
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            cuid.generate(length=bad_high)
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            create_id(length=bad_high)
        with pytest.raises(ValueError, match=r"Length must never exceed 32 characters\."):
            cuid_wrapper(length=bad_high)

    #  Tests that specification boundary lengths MIN_LENGTH (2) and BIG_LENGTH (32) generate valid IDs of that length.
    @pytest.mark.parametrize("valid_length", [MIN_LENGTH, BIG_LENGTH])
    def test_spec_boundary_lengths_generate(self: TestCuid, valid_length: int) -> None:
        cuid_instance = Cuid(length=valid_length)
        generated = cuid_instance.generate()
        assert len(generated) == valid_length
        assert is_cuid(generated)

        cuid = Cuid()
        generated = cuid.generate(length=valid_length)
        assert len(generated) == valid_length
        assert is_cuid(generated)

        generated = create_id(length=valid_length)
        assert len(generated) == valid_length
        assert is_cuid(generated)

    #  Tests that MAXIMUM_LENGTH is not part of the public or utils namespaces.
    def test_maximum_length_not_exported(self: TestCuid) -> None:
        assert not hasattr(cuid2, "MAXIMUM_LENGTH")
        assert not hasattr(cuid2.generator, "MAXIMUM_LENGTH")
        assert not hasattr(utils, "MAXIMUM_LENGTH")

    #  Tests that multiple instances of Cuid generate unique IDs.
    def test_generate_multiple_instances_unique_ids(self: TestCuid) -> None:
        cuid1 = Cuid()
        cuid2 = Cuid()
        assert cuid1.generate() != cuid2.generate()

    #  Tests that the same instance of Cuid generates unique IDs.
    def test_generate_unique_ids(self: TestCuid) -> None:
        cuid = Cuid()
        assert cuid.generate() != cuid.generate()

    #  Tests that the constructor sets default values if not provided.
    def test_constructor_default_values(self: TestCuid) -> None:
        # Initialize Cuid with default values
        cuid = Cuid()

        # Assert that the values are set to their default values
        assert type(cuid._state.random) is SystemRandom
        assert callable(cuid._state.counter)
        assert cuid._length == DEFAULT_LENGTH
        assert isinstance(cuid._state.fingerprint, str)

    #  Tests that generate() returns a string of specified length.
    def test_generate_specified_length(self: TestCuid) -> None:
        cuid = Cuid(length=10)
        result = cuid.generate()
        assert len(result) == 10

    #  Tests that the constructor initializes random, counter, length, and fingerprint.
    def test_constructor_initializes_members(self: TestCuid, mocker: Mock) -> None:
        # Arrange
        mock_random_class = mocker.Mock()
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        mock_random_class.return_value = mock_random
        mock_counter = mocker.Mock()
        mock_fingerprint = mocker.Mock()

        # Act
        cuid = Cuid(random_generator=mock_random_class, counter=mock_counter, fingerprint=mock_fingerprint)

        # Assert
        assert cuid._state.random == mock_random_class()
        mock_counter.assert_called_once_with(INITIAL_COUNT_MAX // 2)
        assert cuid._state.counter == mock_counter.return_value
        assert cuid._length == DEFAULT_LENGTH
        assert cuid._state.fingerprint == mock_fingerprint(random_generator=cuid._state.random)

    #  Tests that generate() uses base36 encoding and creates a hash.
    def test_generate_uses_base36_encoding(self: TestCuid, mocker: Mock) -> None:
        # Arrange
        mock_random_class = mocker.Mock()
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        mock_random_class.return_value = mock_random
        mock_counter = mocker.Mock()
        mock_counter.return_value = lambda: 123456789
        mock_fingerprint = mocker.Mock(return_value="abcdefg")
        mocker.patch("time.time_ns", return_value=1627584000000000000)  # 2021-07-30 00:00:00 UTC

        cuid = Cuid(random_generator=mock_random_class, counter=mock_counter, fingerprint=mock_fingerprint)

        # Act
        result = cuid.generate()

        # Assert
        assert result.startswith("n")
        assert len(result) == DEFAULT_LENGTH
        assert result == "n8xjuve9pq2189v81u8xb7rq"
        assert cuid.generate() == result

    def test_generate_thread_safety_custom_random(self: TestCuid) -> None:
        """Tests that Cuid.generate() serializes calls to a non-reentrant custom random generator across threads."""

        class _NonReentrantRandom(random.Random):
            def __init__(self: _NonReentrantRandom, seed: int) -> None:
                super().__init__(seed)
                self._busy = False

            def getrandbits(self: _NonReentrantRandom, k: int) -> int:
                if self._busy:
                    msg = "Concurrent access to non-reentrant random generator"
                    raise RuntimeError(msg)
                self._busy = True
                try:
                    time.sleep(0)
                    return super().getrandbits(k)
                finally:
                    self._busy = False

        cuid = Cuid(random_generator=lambda: _NonReentrantRandom(42))
        num_threads = 8
        ids_per_thread = 25
        barrier = threading.Barrier(num_threads)
        buckets: list[list[str]] = [[] for _ in range(num_threads)]
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                barrier.wait()
                buckets[index] = [cuid.generate() for _ in range(ids_per_thread)]
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        generated = [cid for bucket in buckets for cid in bucket]
        assert len(generated) == num_threads * ids_per_thread
        assert len(set(generated)) == len(generated)
        assert all(is_cuid(cid) for cid in generated)

    def test_generate_reentrant_call_on_same_thread_does_not_deadlock(self: TestCuid) -> None:
        """Tests that generate() re-entered on the same thread (as from a signal handler) completes."""

        class _ReentrantRandom(random.Random):
            def __init__(self: _ReentrantRandom, seed: int) -> None:
                super().__init__(seed)
                self.cuid: Cuid | None = None
                self.entered = False
                self.nested: list[str] = []

            def getrandbits(self: _ReentrantRandom, k: int) -> int:
                if self.cuid is not None and not self.entered:
                    self.entered = True
                    self.nested.append(self.cuid.generate())
                return super().getrandbits(k)

        rng = _ReentrantRandom(1)
        cuid = Cuid(random_generator=lambda: rng)
        rng.cuid = cuid
        outer: list[str] = []
        thread = threading.Thread(target=lambda: outer.append(cuid.generate()), daemon=True)
        thread.start()
        thread.join(timeout=10)

        assert not thread.is_alive(), "re-entrant generate() deadlocked on the instance lock"
        assert len(outer) == 1
        assert len(rng.nested) == 1
        assert is_cuid(outer[0])
        assert is_cuid(rng.nested[0])
        assert outer[0] != rng.nested[0]

    def test_module_level_random_seed_does_not_affect_default_cuid(
        self: TestCuid,
        mocker: Mock,
    ) -> None:
        mocker.patch("time.time_ns", return_value=1627584000000000000)

        module_state = random.getstate()
        try:
            # Positive control: an instance wired to module-level `random` collides when `random.seed()` is reset.
            random.seed(12345)
            vulnerable_1 = Cuid(random_generator=lambda: random).generate()  # type: ignore[arg-type, return-value]
            random.seed(12345)
            vulnerable_2 = Cuid(random_generator=lambda: random).generate()  # type: ignore[arg-type, return-value]
            assert vulnerable_1 == vulnerable_2

            # Default Cuid() uses random.SystemRandom (os.urandom) and is unaffected by random.seed().
            random.seed(12345)
            cuid1 = Cuid()
            random.seed(12345)
            cuid2 = Cuid()
            assert cuid1._state.fingerprint != cuid2._state.fingerprint
            assert cuid1.generate() != cuid2.generate()
        finally:
            random.setstate(module_state)

    def test_default_generator_takes_no_instance_lock(self: TestCuid) -> None:
        """Tests that the thread-safe defaults (SystemRandom, create_counter) skip the per-instance lock."""
        assert Cuid()._state.lock is None
        create_id()
        default_generator = cuid2.generator._default_generator
        assert default_generator is not None
        assert default_generator._state.lock is None

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"random_generator": random.Random},
            {"random_generator": type("_SystemRandomSubclass", (SystemRandom,), {})},
            {"counter": partial(utils.create_counter)},
        ],
        ids=["custom-random", "systemrandom-subclass", "custom-counter"],
    )
    def test_custom_generator_or_counter_keeps_instance_lock(self: TestCuid, kwargs: dict[str, Any]) -> None:
        """Tests that any non-default random generator or counter keeps the re-entrant instance lock."""
        lock = Cuid(**kwargs)._state.lock
        assert lock is not None
        assert type(lock) is type(threading.RLock())

    def test_default_generator_concurrent_ids_are_unique(self: TestCuid) -> None:
        """Tests that a shared default Cuid() draws distinct, consecutive counter values across threads lock-free."""
        cuid = Cuid()
        assert cuid._state.lock is None
        real_counter = cuid._state.counter
        counts: list[int] = []

        def recording_counter() -> int:
            value = real_counter()
            counts.append(value)
            return value

        cuid._state = cuid._state._replace(counter=recording_counter)
        num_threads = 8
        ids_per_thread = 250
        barrier = threading.Barrier(num_threads)
        buckets: list[list[str]] = [[] for _ in range(num_threads)]

        def worker(index: int) -> None:
            barrier.wait()
            buckets[index] = [cuid.generate() for _ in range(ids_per_thread)]

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        generated = [cid for bucket in buckets for cid in bucket]
        assert len(generated) == num_threads * ids_per_thread
        assert len(set(generated)) == len(generated)
        assert sorted(counts) == list(range(min(counts), min(counts) + len(generated)))

    def test_deepcopy_returns_independent_generator(self: TestCuid) -> None:
        """Tests that deepcopy builds fresh state instead of cloning the lock, RNG stream, or counter."""
        cuid = Cuid(random_generator=random.Random, length=10)
        clone = copy.deepcopy(cuid)

        assert type(clone) is Cuid
        assert clone._length == 10
        assert clone._state.lock is not cuid._state.lock
        assert clone._state.random is not cuid._state.random
        assert clone._state.counter is not cuid._state.counter
        assert len(clone.generate()) == 10
        assert is_cuid(copy.deepcopy(Cuid()).generate())

        first, second = copy.deepcopy([cuid, cuid])
        assert first is second

    def test_deepcopy_shares_factories_and_never_clones_their_rng(self: TestCuid) -> None:
        """Tests that deepcopy shares factory objects, so an RNG held by a factory is reused rather than cloned."""

        class _RngSource:
            def __init__(self: _RngSource, seed: int) -> None:
                self.rng = random.Random(seed)  # noqa: S311

            def __call__(self: _RngSource) -> random.Random:
                return self.rng

        source = _RngSource(7)
        cuid = Cuid(random_generator=source)
        clone = copy.deepcopy(cuid)

        assert clone._random_generator is source
        assert clone._state.random is cuid._state.random
        assert clone._counter_factory is cuid._counter_factory
        assert clone._fingerprint_factory is cuid._fingerprint_factory

    def test_deepcopy_preserves_self_references_and_copies_other_attributes(self: TestCuid) -> None:
        """Tests that deepcopy registers the clone in the memo and deep-copies subclass attributes."""

        class _TaggedCuid(Cuid):
            def __init__(self: _TaggedCuid) -> None:
                super().__init__()
                self.me: _TaggedCuid = self
                self.tags: list[str] = ["a"]

        cuid = _TaggedCuid()
        clone = copy.deepcopy(cuid)

        assert type(clone) is _TaggedCuid
        assert clone.me is clone
        assert clone.tags == ["a"]
        assert clone.tags is not cuid.tags

    def test_deepcopy_copies_subclass_slots(self: TestCuid) -> None:
        """Tests that deepcopy deep-copies set `__slots__` attributes (private ones too) and leaves others unset."""

        class _SlottedCuid(Cuid):
            __slots__ = ("__private", "me", "tags", "unset")

            def __init__(self: _SlottedCuid) -> None:
                super().__init__()
                self.me = self
                self.tags = ["a"]
                self.__private = ["b"]

            def private(self: _SlottedCuid) -> list[str]:
                return self.__private

        cuid = _SlottedCuid()
        clone = copy.deepcopy(cuid)

        assert clone.me is clone
        assert clone.tags == ["a"]
        assert clone.tags is not cuid.tags
        assert clone.private() == ["b"]
        assert clone.private() is not cuid.private()
        assert not hasattr(clone, "unset")

    def test_deepcopy_copies_all_slotted_subclass_with_empty_dict(self: TestCuid) -> None:
        """Tests that deepcopy handles a slotted subclass whose __dict__ is empty (object.__getstate__ returns None)."""

        class _AllSlottedCuid(Cuid):
            __slots__ = (
                "_counter_factory",
                "_fingerprint_factory",
                "_length",
                "_pending_source",
                "_random_generator",
                "_state",
                "extra",
            )

            def __init__(self: _AllSlottedCuid) -> None:
                super().__init__()
                self.extra = [1, 2, 3]

        cuid = _AllSlottedCuid()
        assert vars(cuid) == {}
        clone = copy.deepcopy(cuid)
        assert clone.extra == [1, 2, 3]
        assert clone.extra is not cuid.extra
        assert Cuid.is_cuid(clone.generate())

    def test_deepcopy_preserves_slot_alias_to_shared_system_random(self: TestCuid) -> None:
        """Tests that a subclass storing its factory's SystemRandom in __slots__ can still be deep-copied."""

        class _SlottedSystemRandomCuid(Cuid):
            __slots__ = ("rng",)

            def __init__(self: _SlottedSystemRandomCuid) -> None:
                rng = random.SystemRandom()
                super().__init__(random_generator=lambda: rng)
                self.rng = rng

        cuid = _SlottedSystemRandomCuid()
        clone = copy.deepcopy(cuid)
        assert clone.rng is cuid.rng
        assert clone.rng is clone._state.random
        assert Cuid.is_cuid(clone.generate())

    def test_deepcopy_reseeds_reused_random_generator_after_pid_change(self: TestCuid, mocker: Mock) -> None:
        """Tests that deepcopy in a forked child reseeds a reused stateful RNG instead of replaying the stream."""
        rng = random.Random(12345)  # noqa: S311
        cuid = Cuid(random_generator=lambda: rng)
        seed_spy = mocker.spy(rng, "seed")

        same_process_clone = copy.deepcopy(cuid)
        assert same_process_clone._state.random is rng
        seed_spy.assert_not_called()

        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        child_clone = copy.deepcopy(cuid)
        assert child_clone._state.random is rng
        seed_spy.assert_called_once_with()
        assert Cuid.is_cuid(child_clone.generate())

    def test_rebuild_retries_factory_after_failed_child_state_build(self: TestCuid, mocker: Mock) -> None:
        """Tests that a failed post-fork state rebuild does not cache the broken RNG on subsequent calls."""
        calls = 0

        class _BrokenRandom(random.Random):
            def getrandbits(self: _BrokenRandom, k: int) -> int:
                del k
                msg = "transient rng failure"
                raise RuntimeError(msg)

        def rng_factory() -> random.Random:
            nonlocal calls
            calls += 1
            if calls == 2:
                return _BrokenRandom(1)
            return random.Random(calls)  # noqa: S311

        cuid = Cuid(random_generator=rng_factory)
        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        with pytest.raises(RuntimeError, match="transient rng failure"):
            cuid.generate()
        assert calls == 2
        assert Cuid.is_cuid(cuid.generate())
        assert calls == 3

    def test_concurrent_rebuild_retries_factory_after_failed_child_state_build(
        self: TestCuid,
        monkeypatch: pytest.MonkeyPatch,
        mocker: Mock,
    ) -> None:
        """Tests that a thread waiting on a failed pending source retries the factory instead of reusing it."""
        calls = 0
        in_broken_build = threading.Event()
        t2_waiting = threading.Event()

        class _BlockingBrokenRandom(random.Random):
            def getrandbits(self: _BlockingBrokenRandom, k: int) -> int:
                del k
                in_broken_build.set()
                assert t2_waiting.wait(timeout=10)
                msg = "transient concurrent rng failure"
                raise RuntimeError(msg)

        def rng_factory() -> random.Random:
            nonlocal calls
            calls += 1
            return _BlockingBrokenRandom(1) if calls == 2 else random.Random(calls)  # noqa: S311

        cuid = Cuid(random_generator=rng_factory)
        _track_random_locks(monkeypatch, lambda: t2_waiting.set() if threading.current_thread().name == "t2" else None)
        mocker.patch("os.getpid", return_value=os.getpid() + 1)

        first_errors: list[BaseException] = []
        second_results: list[str] = []
        second_errors: list[BaseException] = []

        def run_worker(results: list[str] | None, errors: list[BaseException]) -> None:
            try:
                value = cuid.generate()
                if results is not None:
                    results.append(value)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=run_worker, args=(None, first_errors), name="t1", daemon=True)
        t1.start()
        assert in_broken_build.wait(timeout=10)
        t2 = threading.Thread(target=run_worker, args=(second_results, second_errors), name="t2", daemon=True)
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        assert not t1.is_alive()
        assert not t2.is_alive()
        assert len(first_errors) == 1
        assert isinstance(first_errors[0], RuntimeError)
        assert second_errors == []
        assert len(second_results) == 1
        assert Cuid.is_cuid(second_results[0])
        assert calls == 3

    def test_deepcopy_serializes_reused_random_generator(self: TestCuid) -> None:
        """Tests that copies reusing one RNG instance never draw from it concurrently, even while being copied."""

        class _NonReentrantRandom(random.Random):
            busy = False

            def getrandbits(self: _NonReentrantRandom, k: int) -> int:
                if self.busy:
                    msg = "Concurrent access to non-reentrant random generator"
                    raise RuntimeError(msg)
                self.busy = True
                try:
                    time.sleep(0.0001)
                    return super().getrandbits(k)
                finally:
                    self.busy = False

        rng = _NonReentrantRandom(42)
        cuid = Cuid(random_generator=lambda: rng)
        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                barrier.wait()
                for _ in range(10):
                    copy.deepcopy(cuid).generate()
                    cuid.generate()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []

    def test_deepcopy_shares_lock_of_reused_random_generator_across_pid_change(self: TestCuid, mocker: Mock) -> None:
        """Tests that copies reusing one RNG instance share one lock, including after each rebuilds in a new process."""
        rng = random.Random(7)  # noqa: S311
        cuid = Cuid(random_generator=lambda: rng)
        clone = copy.deepcopy(cuid)
        parent_lock = cuid._state.lock
        assert parent_lock is not None
        assert clone._state.lock is parent_lock

        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        assert cuid.generate() != clone.generate()
        assert cuid._state.lock is not None
        assert cuid._state.lock is not parent_lock
        assert clone._state.lock is cuid._state.lock

    def test_rebuild_never_waits_for_shared_random_lock_while_holding_process_lock(
        self: TestCuid,
        monkeypatch: pytest.MonkeyPatch,
        mocker: Mock,
    ) -> None:
        """Tests that a counter calling create_id() does not deadlock with threads rebuilding a deep copy."""
        rng = random.Random(7)  # noqa: S311
        rng_factory = mocker.Mock(return_value=rng)
        drawing = threading.Event()
        rebuilding = threading.Event()
        rebuilders_waiting = threading.Event()
        waiting_count = 0
        waiting_guard = threading.Lock()

        def on_lock_enter() -> None:
            nonlocal waiting_count
            if threading.current_thread().name.startswith("rebuilder-"):
                with waiting_guard:
                    waiting_count += 1
                    if waiting_count == 2:
                        rebuilders_waiting.set()

        def counter_factory(start: int) -> Callable[[], int]:
            count = utils.create_counter(start)

            def counter() -> int:
                if threading.current_thread().name == "drawer":
                    drawing.set()
                    assert rebuilding.wait(timeout=10)
                    assert rebuilders_waiting.wait(timeout=10)
                    create_id()
                return count()

            return counter

        cuid = Cuid(random_generator=rng_factory, counter=counter_factory)
        clone = copy.deepcopy(cuid)
        _track_random_locks(monkeypatch, on_lock_enter)
        monkeypatch.setattr(cuid2.generator, "_default_generator", Cuid())
        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        cuid.generate()

        def signal_rebuild() -> random.Random:
            rebuilding.set()
            return rng

        rng_factory.reset_mock()
        rng_factory.side_effect = signal_rebuild

        generated: list[str] = []
        drawer = threading.Thread(target=lambda: generated.append(cuid.generate()), name="drawer", daemon=True)
        rebuilders = [
            threading.Thread(target=lambda: generated.append(clone.generate()), name=f"rebuilder-{tag}", daemon=True)
            for tag in "ab"
        ]
        drawer.start()
        assert drawing.wait(timeout=10)
        for thread in rebuilders:
            thread.start()
        for thread in (drawer, *rebuilders):
            thread.join(timeout=5)
            assert not thread.is_alive(), "rebuild and create_id() deadlocked"
        assert len(set(generated)) == 3
        rng_factory.assert_called_once_with()


class TestIsCuid:
    #  Tests that is_cuid accepts well-formed identifiers, including the shortest and longest allowed ones.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("ab", id="minimum-length"),
            pytest.param("a0", id="letter-then-digit"),
            pytest.param("zz", id="last-letter"),
            pytest.param("a" * BIG_LENGTH, id="big-length"),
            pytest.param("z" + "9" * (BIG_LENGTH - 1), id="big-length-digits"),
            pytest.param("a0123456789abcdefgh", id="base36-first-half"),
            pytest.param("zijklmnopqrstuvwxyz", id="base36-second-half"),
            pytest.param("cjld2cjxh0000qzrmn831i7r", id="24-chars-starting-with-c"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", id="24-chars-random"),
            pytest.param("yi7rqj1trke", id="upstream-valid-vector"),
        ],
    )
    def test_is_cuid_valid(self: TestIsCuid, value: str) -> None:
        assert Cuid.is_cuid(value) is True

    #  Tests that is_cuid rejects strings that are too short, too long, or have the wrong shape.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("", id="empty"),
            pytest.param("a", id="single-letter"),
            pytest.param("1", id="single-digit"),
            pytest.param("42", id="digits-only"),
            pytest.param("0a", id="leading-zero"),
            pytest.param("1b", id="leading-digit"),
            pytest.param("9" + "a" * (BIG_LENGTH - 1), id="leading-digit-big-length"),
            pytest.param("a" * (BIG_LENGTH + 1), id="one-over-big-length"),
            pytest.param("a" * 98, id="length-98-over-big-length"),
            pytest.param("a" * 1000, id="far-over-big-length"),
        ],
    )
    def test_is_cuid_invalid_shape_or_length(self: TestIsCuid, value: str) -> None:
        assert Cuid.is_cuid(value) is False

    #  Tests that is_cuid rejects any character outside of [0-9a-z], including case and symbol variants.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("aB", id="trailing-uppercase"),
            pytest.param("Ab", id="leading-uppercase"),
            pytest.param("AB", id="all-uppercase"),
            pytest.param("aaaaDLL", id="upstream-uppercase-vector"),
            pytest.param("-x!ha", id="upstream-symbol-vector"),
            pytest.param("ab*%@#x", id="upstream-symbols-vector"),
            pytest.param("cjld2cjxh0000qzrmn831i7rn!", id="trailing-bang"),
            pytest.param("a-b", id="hyphen"),
            pytest.param("a_b", id="underscore"),
            pytest.param("a.b", id="dot"),
            pytest.param("a/b", id="slash"),
            pytest.param("a b", id="inner-space"),
            pytest.param("a\x00", id="nul-byte"),
        ],
    )
    def test_is_cuid_invalid_characters(self: TestIsCuid, value: str) -> None:
        assert Cuid.is_cuid(value) is False

    #  Tests that is_cuid rejects surrounding whitespace; Python's `$` would wrongly accept a trailing newline.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(" ab", id="leading-space"),
            pytest.param("ab ", id="trailing-space"),
            pytest.param("\tab", id="leading-tab"),
            pytest.param("ab\t", id="trailing-tab"),
            pytest.param("ab\n", id="trailing-newline"),
            pytest.param("ab\r\n", id="trailing-crlf"),
            pytest.param("\nab", id="leading-newline"),
            pytest.param("a\nb", id="inner-newline"),
            pytest.param("ab\n\n", id="trailing-double-newline"),
        ],
    )
    def test_is_cuid_invalid_whitespace(self: TestIsCuid, value: str) -> None:
        assert Cuid.is_cuid(value) is False

    #  Tests that is_cuid only accepts ASCII, guarding against `\d`, `\w`, or re.IGNORECASE regressions.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("a\u0663", id="arabic-indic-digit"),
            pytest.param("\uff41b", id="fullwidth-letter"),
            pytest.param("a\uff11", id="fullwidth-digit"),
            pytest.param("\u00e9a", id="accented-leading-letter"),
            pytest.param("a\u00e9", id="accented-trailing-letter"),
            pytest.param("\u0430b", id="cyrillic-homoglyph-a"),
            pytest.param("ab\u200b", id="zero-width-space"),
            pytest.param("a\u212a", id="kelvin-sign"),
            pytest.param("\u017fa", id="long-s"),
        ],
    )
    def test_is_cuid_invalid_non_ascii(self: TestIsCuid, value: str) -> None:
        assert Cuid.is_cuid(value) is False

    #  Tests that is_cuid returns False, rather than raising, for anything that is not a str.
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(None, id="none"),
            pytest.param(123, id="int"),
            pytest.param(1.5, id="float"),
            pytest.param(True, id="bool"),
            pytest.param(["ab"], id="list"),
            pytest.param(("ab",), id="tuple"),
            pytest.param({"ab"}, id="set"),
            pytest.param({"ab": "ab"}, id="dict"),
            pytest.param(b"ab", id="bytes"),
            pytest.param(bytearray(b"ab"), id="bytearray"),
            pytest.param(object(), id="object"),
        ],
    )
    def test_is_cuid_invalid_non_string(self: TestIsCuid, value: object) -> None:
        assert Cuid.is_cuid(value) is False  # type: ignore[arg-type]

    #  Tests that is_cuid accepts str subclasses, since they are still strings.
    def test_is_cuid_str_subclass(self: TestIsCuid) -> None:
        class MyStr(str):
            __slots__ = ()

        assert Cuid.is_cuid(MyStr("abc")) is True

    #  Tests that min_length and max_length narrow the allowed range, inclusive of both bounds.
    @pytest.mark.parametrize(
        ("value", "kwargs", "expected"),
        [
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 20}, True, id="min-below-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 24}, True, id="min-equals-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 25}, False, id="min-above-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"max_length": 25}, True, id="max-above-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"max_length": 24}, True, id="max-equals-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"max_length": 23}, False, id="max-below-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"max_length": 5}, False, id="max-far-below-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 24, "max_length": 24}, True, id="exact-length"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 20, "max_length": 30}, True, id="inside-range"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 25, "max_length": 30}, False, id="below-range"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 2, "max_length": 23}, False, id="above-range"),
            pytest.param("dlwvlnik2o0lh47uh4kg6q8j", {"min_length": 30, "max_length": 20}, False, id="inverted-range"),
            pytest.param("ab", {"min_length": 2}, True, id="shortest-at-min"),
            pytest.param("ab", {"max_length": 2}, True, id="shortest-at-max"),
            pytest.param("ab", {"min_length": 3}, False, id="shortest-below-min"),
            pytest.param("ab", {"max_length": 1}, False, id="shortest-above-max"),
            pytest.param("abc", {"min_length": 3, "max_length": 3}, True, id="exact-length-three"),
        ],
    )
    def test_is_cuid_length_bounds(
        self: TestIsCuid,
        value: str,
        kwargs: dict[str, int],
        expected: bool,
    ) -> None:
        assert Cuid.is_cuid(value, **kwargs) is expected

    #  Tests that min_length cannot go below 2: the identifier shape always needs 2+ characters.
    @pytest.mark.parametrize("min_length", [1, 0, -1, -5, -(10**9)])
    @pytest.mark.parametrize("value", ["", "a", "1"])
    def test_is_cuid_min_length_cannot_go_below_minimum(
        self: TestIsCuid,
        value: str,
        min_length: int,
    ) -> None:
        assert Cuid.is_cuid(value, min_length=min_length) is False

    #  Tests that lowering min_length still accepts valid identifiers.
    @pytest.mark.parametrize("min_length", [2, 1, 0, -1])
    def test_is_cuid_min_length_below_minimum_still_accepts_valid(self: TestIsCuid, min_length: int) -> None:
        assert Cuid.is_cuid("ab", min_length=min_length) is True

    #  Tests that max_length cannot go above BIG_LENGTH, matching the generator's own limit.
    @pytest.mark.parametrize("max_length", [BIG_LENGTH + 1, 98, 200, 10**9])
    def test_is_cuid_max_length_cannot_exceed_big_length(self: TestIsCuid, max_length: int) -> None:
        assert Cuid.is_cuid("a" * (BIG_LENGTH + 1), max_length=max_length) is False
        assert Cuid.is_cuid("a" * 150, max_length=max_length) is False
        assert Cuid.is_cuid("a" * BIG_LENGTH, max_length=max_length) is True

    #  Tests that a min_length above BIG_LENGTH can never match.
    def test_is_cuid_min_length_above_big_length(self: TestIsCuid) -> None:
        assert Cuid.is_cuid("a" * BIG_LENGTH, min_length=BIG_LENGTH + 1) is False

    #  Tests that max_length below 2 can never match.
    @pytest.mark.parametrize("max_length", [1, 0, -1])
    def test_is_cuid_max_length_below_minimum(self: TestIsCuid, max_length: int) -> None:
        assert Cuid.is_cuid("ab", max_length=max_length) is False

    #  Tests that non-integer bounds raise TypeError instead of being silently accepted.
    @pytest.mark.parametrize(
        "kwargs",
        [
            pytest.param({"min_length": None}, id="min-none"),
            pytest.param({"max_length": None}, id="max-none"),
            pytest.param({"min_length": "2"}, id="min-str"),
            pytest.param({"max_length": "5"}, id="max-str"),
        ],
    )
    def test_is_cuid_non_integer_bounds_raise(self: TestIsCuid, kwargs: dict[str, object]) -> None:
        with pytest.raises(TypeError):
            Cuid.is_cuid("abc", **kwargs)  # type: ignore[arg-type]

    #  Tests that is_cuid can be called on an instance as well as on the class.
    def test_is_cuid_callable_on_instance(self: TestIsCuid) -> None:
        cuid = Cuid()
        assert cuid.is_cuid(cuid.generate()) is True
        assert cuid.is_cuid("NOT-A-CUID") is False

    #  Tests that every generated id validates for every supported length, including the boundaries.
    @pytest.mark.parametrize("length", [MIN_LENGTH, 3, 10, DEFAULT_LENGTH, BIG_LENGTH])
    def test_is_cuid_accepts_generated_ids(self: TestIsCuid, length: int) -> None:
        cuid = Cuid(length=length)
        for _ in range(250):
            generated = cuid.generate()
            assert len(generated) == length
            assert is_cuid(generated) is True
            assert Cuid.is_cuid(generated) is True

    #  Tests that ids generated via generate(length=...) and via the wrapper also validate.
    def test_is_cuid_accepts_generate_override_and_wrapper(self: TestIsCuid) -> None:
        cuid = Cuid()
        wrapper = cuid_wrapper()
        for _ in range(250):
            assert Cuid.is_cuid(cuid.generate(length=8)) is True
            assert Cuid.is_cuid(wrapper()) is True

    #  Tests that a tightened min/max still accepts a generated id of exactly that length.
    def test_is_cuid_generated_id_exact_bounds(self: TestIsCuid) -> None:
        generated = Cuid().generate()
        assert Cuid.is_cuid(generated, min_length=DEFAULT_LENGTH, max_length=DEFAULT_LENGTH) is True
        assert Cuid.is_cuid(generated, min_length=DEFAULT_LENGTH + 1) is False
        assert Cuid.is_cuid(generated, max_length=DEFAULT_LENGTH - 1) is False

    #  Tests that mutating a generated id in each way is detected.
    def test_is_cuid_detects_mutated_generated_id(self: TestIsCuid) -> None:
        generated = Cuid().generate()
        assert Cuid.is_cuid(generated) is True
        assert Cuid.is_cuid("1" + generated[1:]) is False
        assert Cuid.is_cuid(generated.upper()) is False
        assert Cuid.is_cuid(generated + " ") is False
        assert Cuid.is_cuid(generated + "\n") is False
        assert Cuid.is_cuid(generated[:-1] + "!") is False
        assert Cuid.is_cuid("") is False

    #  Tests that top-level is_cuid is exported and behaves identically to Cuid.is_cuid.
    def test_top_level_is_cuid_export(self: TestIsCuid) -> None:
        assert is_cuid is Cuid.is_cuid
        generated = Cuid().generate()
        assert is_cuid(generated) is True
        assert is_cuid("yi7rqj1trke") is True
        assert is_cuid("NOT-A-CUID") is False
        assert is_cuid("") is False
        assert is_cuid(generated, min_length=DEFAULT_LENGTH, max_length=DEFAULT_LENGTH) is True
        assert is_cuid(generated, min_length=DEFAULT_LENGTH + 1) is False


class TestCreateId:
    def test_create_id_lazy_singleton(self: TestCreateId, mocker: Mock) -> None:
        """Tests that create_id() lazily initializes _default_generator and reuses the singleton instance."""
        assert cuid2.generator._default_generator is None
        spy = mocker.spy(cuid2.generator, "Cuid")
        first_id: str = create_id()
        first_generator = cuid2.generator._default_generator
        assert isinstance(first_generator, Cuid)
        assert spy.call_count == 1
        second_id: str = create_id()
        assert cuid2.generator._default_generator is first_generator
        assert spy.call_count == 1
        assert first_id != second_id

    def test_create_id_default_length(self: TestCreateId) -> None:
        """Tests that create_id() generates a valid 24-character CUID2 string by default."""
        generated: str = create_id()
        assert isinstance(generated, str)
        assert len(generated) == DEFAULT_LENGTH
        assert is_cuid(generated) is True

    @pytest.mark.parametrize("length", [MIN_LENGTH, 16, BIG_LENGTH])
    def test_create_id_custom_length(self: TestCreateId, length: int) -> None:
        """Tests that create_id() generates a valid CUID2 string of the specified length."""
        generated: str = create_id(length=length)
        assert len(generated) == length
        assert is_cuid(generated) is True

    def test_create_id_unique_ids(self: TestCreateId) -> None:
        """Tests that consecutive create_id() calls return distinct IDs."""
        assert create_id() != create_id()

    @pytest.mark.parametrize(
        ("invalid_length", "expected_match"),
        [
            (1, r"Length must be at least 2 characters\."),
            (0, r"Length must be at least 2 characters\."),
            (-1, r"Length must be at least 2 characters\."),
            (True, r"Length must be at least 2 characters\."),
            (False, r"Length must be at least 2 characters\."),
            (BIG_LENGTH + 1, r"Length must never exceed 32 characters\."),
            (98, r"Length must never exceed 32 characters\."),
        ],
    )
    def test_create_id_invalid_length(
        self: TestCreateId,
        invalid_length: int,
        expected_match: str,
    ) -> None:
        """Tests that create_id() raises ValueError when length is out of bounds, before building the default."""
        assert cuid2.generator._default_generator is None
        with pytest.raises(ValueError, match=expected_match):
            create_id(length=invalid_length)
        assert cuid2.generator._default_generator is None

    def test_create_id_concurrent_first_call_singleton(self: TestCreateId, mocker: Mock) -> None:
        """Tests that concurrent first-time create_id() calls initialize _default_generator once."""
        assert cuid2.generator._default_generator is None
        real_cuid = cuid2.generator.Cuid

        def slow_cuid() -> Cuid:
            # Widen the race window so every thread reaches the None check while the first is still constructing,
            # which makes an unsynchronized singleton fail deterministically on GIL and free-threaded builds alike.
            time.sleep(0.05)
            return real_cuid()

        spy = mocker.patch.object(cuid2.generator, "Cuid", side_effect=slow_cuid)
        num_threads = 8
        ids_per_thread = 25
        barrier = threading.Barrier(num_threads)
        buckets: list[list[str]] = [[] for _ in range(num_threads)]

        def worker(index: int) -> None:
            barrier.wait()
            buckets[index] = [create_id() for _ in range(ids_per_thread)]

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert spy.call_count == 1
        generated = [cid for bucket in buckets for cid in bucket]
        assert len(generated) == num_threads * ids_per_thread
        assert len(set(generated)) == len(generated)
        assert all(is_cuid(cid) for cid in generated)

    def test_create_id_double_checked_locking_inner_branch(
        self: TestCreateId,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Deterministically exercises the inner 'generator is not None' branch of double-checked locking."""
        assert cuid2.generator._default_generator is None
        pre_created = Cuid()

        class _PrepopulatingLock:
            def __enter__(self: _PrepopulatingLock) -> None:
                cuid2.generator._default_generator = pre_created

            def __exit__(self: _PrepopulatingLock, *_args: object) -> None:
                return None

        monkeypatch.setattr(cuid2.generator, "_process_locks", {os.getpid(): _PrepopulatingLock()})
        generated = create_id()
        assert is_cuid(generated)
        assert cuid2.generator._default_generator is pre_created


class TestCuidWrapper:
    def test_cuid_wrapper_is_callable(self: TestCuidWrapper) -> None:
        """Tests that cuid_wrapper() returns a functools.partial bound to create_id."""
        cuid_func: Callable[[], str] = cuid_wrapper()
        assert callable(cuid_func)
        assert isinstance(cuid_func, partial)
        assert cuid_func.func is create_id
        assert cuid_func.args == ()
        assert cuid_func.keywords == {"length": DEFAULT_LENGTH}

    def test_cuid_wrapper_delegates_to_create_id_lazily(self: TestCuidWrapper, mocker: Mock) -> None:
        """Tests that cuid_wrapper() is lazy at creation time and delegates to create_id()."""
        spy = mocker.spy(cuid2.generator, "create_id")
        cuid_func: Callable[[], str] = cuid_wrapper(length=10)
        assert cuid2.generator._default_generator is None
        assert spy.call_count == 0
        generated: str = cuid_func()
        assert len(generated) == 10
        assert spy.call_count == 1
        spy.assert_called_once_with(length=10)

    def test_cuid_wrapper_return_type(self: TestCuidWrapper) -> None:
        """Tests that the function returns a callable that generates a CUID string."""
        cuid_func: Callable[[], str] = cuid_wrapper()
        assert isinstance(cuid_func(), str)

    def test_cuid_wrapper_no_parameters(self: TestCuidWrapper) -> None:
        """Tests that positional length raises TypeError while keyword override is accepted by partial."""
        cuid_func: Callable[[], str] = cuid_wrapper()
        with pytest.raises(
            TypeError,
            match=r"create_id\(\) got multiple values for argument 'length'",
        ):
            cuid_func(DEFAULT_LENGTH)  # type: ignore[call-arg]
        overridden: str = cuid_func(length=10)  # type: ignore[call-arg]
        assert len(overridden) == 10
        assert is_cuid(overridden) is True

    def test_cuid_wrapper_pickle_round_trip(self: TestCuidWrapper) -> None:
        """Tests that the returned functools.partial can be pickled and unpickled."""
        restored = pickle.loads(pickle.dumps(cuid_wrapper(length=10)))  # noqa: S301
        assert isinstance(restored, partial)
        assert restored.func is create_id
        assert restored.keywords == {"length": 10}
        assert len(restored()) == 10

    def test_cuid_wrapper_length(self: TestCuidWrapper) -> None:
        """Tests that the function returns a callable that generates a CUID string with the default length."""
        cuid_func: Callable[[], str] = cuid_wrapper()
        assert len(cuid_func()) == DEFAULT_LENGTH

    @pytest.mark.parametrize("length", [MIN_LENGTH, 10, BIG_LENGTH])
    def test_cuid_wrapper_custom_length(self: TestCuidWrapper, length: int) -> None:
        """Tests that cuid_wrapper generates a CUID string with a specified length."""
        cuid_func: Callable[[], str] = cuid_wrapper(length=length)
        assert len(cuid_func()) == length

    @pytest.mark.parametrize(
        ("invalid_length", "expected_match"),
        [
            (1, r"Length must be at least 2 characters\."),
            (0, r"Length must be at least 2 characters\."),
            (-1, r"Length must be at least 2 characters\."),
            (True, r"Length must be at least 2 characters\."),
            (False, r"Length must be at least 2 characters\."),
            (BIG_LENGTH + 1, r"Length must never exceed 32 characters\."),
            (98, r"Length must never exceed 32 characters\."),
        ],
    )
    def test_cuid_wrapper_invalid_length(
        self: TestCuidWrapper,
        invalid_length: int,
        expected_match: str,
    ) -> None:
        """Tests that cuid_wrapper raises ValueError when length is out of bounds."""
        with pytest.raises(ValueError, match=expected_match):
            cuid_wrapper(length=invalid_length)


def _fork_child_worker(custom_cuid: Cuid, conn: Connection[Any, Any]) -> None:
    try:
        default_ids = [create_id() for _ in range(20)]
        custom_ids = [custom_cuid.generate() for _ in range(20)]
        default_generator = cuid2.generator._default_generator
        default_fingerprint = "" if default_generator is None else default_generator._state.fingerprint
        conn.send((os.getpid(), default_fingerprint, custom_cuid._state.fingerprint, default_ids, custom_ids))
    finally:
        conn.close()


class TestForkSafety:
    def test_generate_rebuilds_state_when_pid_changes(self: TestForkSafety, mocker: Mock) -> None:
        """Tests that generate() replaces the lock, RNG, counter, and fingerprint once per new process ID."""
        cuid = Cuid(random_generator=random.Random)
        old_state = cuid._state
        assert old_state.pid == os.getpid()

        mocker.patch("os.getpid", return_value=old_state.pid + 1)
        assert is_cuid(cuid.generate())

        new_state = cuid._state
        assert new_state.pid == old_state.pid + 1
        assert new_state.lock is not old_state.lock
        assert new_state.random is not old_state.random
        assert new_state.counter is not old_state.counter
        assert new_state.fingerprint != old_state.fingerprint
        assert is_cuid(cuid.generate())
        assert cuid._state is new_state

    def test_default_generator_rebuilds_lock_free_state_when_pid_changes(
        self: TestForkSafety,
        mocker: Mock,
    ) -> None:
        """Tests that the default Cuid() rebuilds its RNG, counter, and fingerprint per process with no lock."""
        cuid = Cuid()
        old_state = cuid._state
        assert old_state.lock is None

        mocker.patch("os.getpid", return_value=old_state.pid + 1)
        assert is_cuid(cuid.generate())

        new_state = cuid._state
        assert new_state.pid == old_state.pid + 1
        assert new_state.lock is None
        assert new_state.random is not old_state.random
        assert new_state.counter is not old_state.counter
        assert new_state.fingerprint != old_state.fingerprint

    def test_pid_change_reseeds_shared_random_and_tolerates_seedless_rng(
        self: TestForkSafety,
        mocker: Mock,
    ) -> None:
        """Tests that a reused RNG instance is reseeded after a PID change and that RNGs without .seed() work."""
        shared_rng = random.Random(999)  # noqa: S311
        cuid_shared = Cuid(random_generator=lambda: shared_rng)
        unreseeded_rng = random.Random()  # noqa: S311
        unreseeded_rng.setstate(shared_rng.getstate())
        # Draws made by the rebuild (counter + fingerprint entropy) and by one generate() (letter + salt).
        for draw_bits in (
            utils._COUNTER_DRAW_BITS,
            (36**BIG_LENGTH).bit_length() + 64,
            (26 * 36**DEFAULT_LENGTH).bit_length() + 64,
        ):
            _ = unreseeded_rng.getrandbits(draw_bits)
        seed_spy = mocker.spy(shared_rng, "seed")

        class _SeedlessRng:
            def getrandbits(self: _SeedlessRng, k: int) -> int:
                return 1 << (k - 2)

        seedless = _SeedlessRng()
        cuid_seedless = Cuid(random_generator=lambda: seedless)  # type: ignore[arg-type, return-value]

        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        assert is_cuid(cuid_shared.generate())
        assert is_cuid(cuid_seedless.generate())

        seed_spy.assert_called_once_with()
        assert cuid_shared._state.random is shared_rng
        assert shared_rng.getstate() != unreseeded_rng.getstate()
        assert cuid_seedless._state.pid == os.getpid()
        assert cuid_seedless._state.random.getrandbits(4) == 4

    def test_rebuild_failure_propagates_without_affecting_other_instances(
        self: TestForkSafety,
        mocker: Mock,
    ) -> None:
        """Tests that a factory failing in a new process raises from that instance only and is retried later."""
        parent_pid = os.getpid()
        fail = {"enabled": True}

        def flaky_fingerprint(random_generator: object) -> str:  # noqa: ARG001
            if fail["enabled"] and os.getpid() != parent_pid:
                msg = "fingerprint source unavailable"
                raise OSError(msg)
            return "f" * BIG_LENGTH

        flaky = Cuid(fingerprint=flaky_fingerprint)
        healthy = Cuid()
        stale_state = flaky._state

        mocker.patch("os.getpid", return_value=parent_pid + 1)
        with pytest.raises(OSError, match="fingerprint source unavailable"):
            flaky.generate()
        assert flaky._state is stale_state
        assert is_cuid(healthy.generate())
        assert healthy._state.pid == parent_pid + 1

        fail["enabled"] = False
        assert is_cuid(flaky.generate())
        assert flaky._state.pid == parent_pid + 1

    def test_pid_change_never_acquires_inherited_locks(
        self: TestForkSafety,
        monkeypatch: pytest.MonkeyPatch,
        mocker: Mock,
    ) -> None:
        """Tests that a new process never waits on instance or default-generator locks held at fork time."""
        monkeypatch.setattr(cuid2.generator, "_default_generator", None)
        cuid = Cuid(random_generator=random.Random)
        inherited_instance_lock = cuid._state.lock
        assert inherited_instance_lock is not None
        inherited_process_lock = cuid2.generator._process_lock(os.getpid())
        child_pid = os.getpid() + 1
        holding = threading.Event()
        release = threading.Event()

        def hold_locks() -> None:
            with inherited_instance_lock, inherited_process_lock:
                holding.set()
                release.wait()

        holder = threading.Thread(target=hold_locks, daemon=True)
        holder.start()
        assert holding.wait(timeout=10)
        generated: list[str] = []
        try:
            mocker.patch("os.getpid", return_value=child_pid)
            worker = threading.Thread(target=lambda: generated.extend([cuid.generate(), create_id()]), daemon=True)
            worker.start()
            worker.join(timeout=10)
            assert not worker.is_alive(), "generate()/create_id() blocked on a lock held at fork time"
        finally:
            release.set()
            holder.join(timeout=10)

        assert len(generated) == 2
        assert all(is_cuid(cid) for cid in generated)
        assert cuid._state.lock is not inherited_instance_lock
        assert cuid2.generator._process_locks[child_pid] is not inherited_process_lock

    def test_child_threads_rebuild_state_and_default_generator_once(
        self: TestForkSafety,
        monkeypatch: pytest.MonkeyPatch,
        mocker: Mock,
    ) -> None:
        """Tests that threads racing the first calls after a PID change rebuild each instance and the default once."""
        monkeypatch.setattr(cuid2.generator, "_default_generator", None)
        factory = mocker.Mock(side_effect=random.Random)
        cuid = Cuid(random_generator=factory)
        real_cuid = cuid2.generator.Cuid
        default_constructor = mocker.patch.object(cuid2.generator, "Cuid", side_effect=real_cuid)
        mocker.patch("os.getpid", return_value=os.getpid() + 1)
        num_threads = 8
        barrier = threading.Barrier(num_threads)
        locks: list[object] = []

        def worker() -> None:
            barrier.wait()
            cuid.generate()
            create_id()
            locks.append(cuid._state.lock)

        threads = [threading.Thread(target=worker) for _ in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert factory.call_count == 2  # construction plus exactly one rebuild for the new process
        assert default_constructor.call_count == 1
        assert len({id(lock) for lock in locks}) == 1

    def test_rebuild_skipped_when_another_thread_already_rebuilt(
        self: TestForkSafety,
        monkeypatch: pytest.MonkeyPatch,
        mocker: Mock,
    ) -> None:
        """Deterministically exercises the re-check that skips a rebuild finished by another thread."""
        cuid = Cuid()
        child_pid = os.getpid() + 1
        rebuilt_elsewhere = cuid._state._replace(pid=child_pid)

        class _RebuildingLock:
            def __enter__(self: _RebuildingLock) -> None:
                cuid._state = rebuilt_elsewhere

            def __exit__(self: _RebuildingLock, *_args: object) -> None:
                return None

        monkeypatch.setattr(cuid2.generator, "_process_locks", {child_pid: _RebuildingLock()})
        mocker.patch("os.getpid", return_value=child_pid)
        assert is_cuid(cuid.generate())
        assert cuid._state is rebuilt_elsewhere

    @pytest.mark.skipif(
        "fork" not in multiprocessing.get_all_start_methods(),
        reason="POSIX fork start method required",
    )
    @pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
    def test_posix_fork_children_reinitialize_despite_held_locks(
        self: TestForkSafety,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Tests that forked children never block on inherited held locks and get independent RNG streams."""
        monkeypatch.setattr(cuid2.generator, "_default_generator", None)
        shared_rng = random.Random(12345)  # noqa: S311
        custom_cuid = Cuid(random_generator=lambda: shared_rng)
        parent_fingerprint = custom_cuid._state.fingerprint
        inherited_instance_lock = custom_cuid._state.lock
        assert inherited_instance_lock is not None
        inherited_process_lock = cuid2.generator._process_lock(os.getpid())
        holding = threading.Event()
        release = threading.Event()

        def hold_locks() -> None:
            with inherited_instance_lock, inherited_process_lock:
                holding.set()
                release.wait()

        holder = threading.Thread(target=hold_locks, daemon=True)
        holder.start()
        assert holding.wait(timeout=10)

        ctx = multiprocessing.get_context("fork")
        parent_conns: list[Connection[Any, Any]] = []
        procs: list[BaseProcess] = []
        results: list[tuple[int, str, str, list[str], list[str]]] = []
        try:
            for _ in range(2):
                parent_conn, child_conn = ctx.Pipe(duplex=False)
                proc: BaseProcess = ctx.Process(target=_fork_child_worker, args=(custom_cuid, child_conn))
                proc.start()
                child_conn.close()
                parent_conns.append(parent_conn)
                procs.append(proc)
            for conn in parent_conns:
                assert conn.poll(10), "forked child did not respond; it may be blocked on an inherited lock"
                results.append(conn.recv())
        finally:
            release.set()
            holder.join(timeout=10)
            for conn in parent_conns:
                conn.close()
            for proc in procs:
                proc.join(timeout=10)
                if proc.is_alive():
                    proc.kill()
                    proc.join()

        assert [proc.exitcode for proc in procs] == [0, 0]
        (
            (pid_a, default_fp_a, custom_fp_a, default_a, custom_a),
            (pid_b, default_fp_b, custom_fp_b, default_b, custom_b),
        ) = results
        assert os.getpid() not in {pid_a, pid_b}
        assert pid_a != pid_b
        assert parent_fingerprint not in {custom_fp_a, custom_fp_b}
        assert custom_fp_a != custom_fp_b
        assert default_fp_a != default_fp_b
        # The leading letter comes from the RNG alone; without a reseed both children replay shared_rng's stream.
        assert [cid[0] for cid in custom_a] != [cid[0] for cid in custom_b]
        assert set(default_a).isdisjoint(default_b)
        assert set(custom_a).isdisjoint(custom_b)
