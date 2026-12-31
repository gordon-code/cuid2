"""Core CUID2 generator class, validation, and module-level helper functions."""

from __future__ import annotations

import operator
import os
import re
import threading
import time
from contextlib import suppress
from copy import copy, deepcopy
from functools import partial
from random import SystemRandom  # secrets.SystemRandom re-exports random.SystemRandom (os.urandom CSPRNG)
from typing import TYPE_CHECKING, NamedTuple, cast
from weakref import WeakValueDictionary

from cuid2 import utils
from cuid2.utils import BIG_LENGTH, DEFAULT_LENGTH, INITIAL_COUNT_MAX, MIN_LENGTH

__all__ = [
    "BIG_LENGTH",
    "DEFAULT_LENGTH",
    "INITIAL_COUNT_MAX",
    "MIN_LENGTH",
    "Cuid",
    "create_id",
    "cuid_wrapper",
    "is_cuid",
]

if TYPE_CHECKING:
    from collections.abc import Callable
    from random import Random
    from typing import ClassVar, Final, Protocol

    class FingerprintCallable(Protocol):
        """Protocol for fingerprint generator callables."""

        def __call__(self: FingerprintCallable, random_generator: Random) -> str:
            """Generate a host/process fingerprint using the provided random generator."""
            ...

    class IsCuidCallable(Protocol):
        """Protocol for the CUID2 validation callable."""

        def __call__(
            self: IsCuidCallable,
            cuid_str: str,
            min_length: int = MIN_LENGTH,
            max_length: int = BIG_LENGTH,
        ) -> bool:
            """Validate whether a string is a CUID2 identifier within the given length bounds."""
            ...


_CUID_REGEX: Final[re.Pattern[str]] = re.compile(r"^[a-z][0-9a-z]+\Z")


def _validate_length(length: int) -> int:
    """Validate and normalize the requested CUID length to a built-in integer.

    Parameters
    ----------
    length : int
        The requested CUID length to validate.

    Returns
    -------
    int
        The validated CUID length as a built-in ``int`` in ``MIN_LENGTH``..``BIG_LENGTH``.

    Raises
    ------
    ValueError
        If `length` is a boolean, less than `MIN_LENGTH` (2), or greater than `BIG_LENGTH` (32).
    TypeError
        If `length` is not an integer (a float, `Decimal`, `Fraction`, or string, for example).
    """
    resolved: int = operator.index(length)
    if resolved < MIN_LENGTH:
        msg = f"Length must be at least {MIN_LENGTH} characters."
        raise ValueError(msg)
    if resolved > BIG_LENGTH:
        msg = f"Length must never exceed {BIG_LENGTH} characters."
        raise ValueError(msg)
    return resolved


def is_cuid(cuid_str: str, min_length: int = MIN_LENGTH, max_length: int = BIG_LENGTH) -> bool:
    """Validate whether a given string is a valid CUID2 identifier.

    Parameters
    ----------
    cuid_str : str
        The string to validate as a CUID2 identifier.
    min_length : int, default=MIN_LENGTH (2)
        The minimum allowed length of the identifier. Values below 2 have no effect, since a valid
        identifier always has a leading letter followed by at least one more character.
    max_length : int, default=BIG_LENGTH (32)
        The maximum allowed length of the identifier. Values above `BIG_LENGTH` are clamped to it.

    Returns
    -------
    bool
        True if `cuid_str` is a string starting with a lowercase ASCII letter followed by
        lowercase base36 characters and has length between `min_length` and `max_length`
        inclusive; False otherwise. The length bounds can only narrow the range of valid
        lengths (2 to `BIG_LENGTH`), never widen it.
    """
    max_length = min(max_length, BIG_LENGTH)
    return (
        isinstance(cuid_str, str)  # pyright: ignore[reportUnnecessaryIsInstance]
        and min_length <= len(cuid_str) <= max_length
        and bool(_CUID_REGEX.match(cuid_str))
    )


class _StateSource(NamedTuple):
    """Random generator and locks from which one instance builds its state for process `pid`."""

    pid: int
    random: Random
    lock: threading.RLock | None
    build_lock: threading.RLock


class _GeneratorState(NamedTuple):
    """Per-process generator state, replaced as a whole when a forked child process first generates an ID."""

    pid: int
    lock: threading.RLock | None
    random: Random
    draw: Callable[[int], tuple[str, str]]
    counter: Callable[[], int]
    fingerprint: str


# Factories are shared by reference when a Cuid is deep-copied so that RNG objects they hold are never cloned.
_SHARED_ON_DEEPCOPY: Final[frozenset[str]] = frozenset(
    {"_random_generator", "_counter_factory", "_fingerprint_factory", "_pending_source", "_state"},
)
_process_locks: Final[dict[int, threading.RLock]] = {}


def _process_lock(pid: int) -> threading.RLock:
    """Return the lock that serializes random and default generator creation within process `pid`.

    Keyed by process ID so a forked child never acquires a lock inherited from its parent, which a parent thread
    that does not exist in the child may hold; `dict.setdefault` gives every thread of a process the same lock.
    """
    return _process_locks.setdefault(pid, threading.RLock())


# Keyed by process ID and id() of the random generator. Each _StateSource and _GeneratorState holds both the
# generator and its lock, so an entry lasts only while its generator is alive and a recycled id() finds no stale lock.
_random_locks: Final[WeakValueDictionary[tuple[int, int], threading.RLock]] = WeakValueDictionary()


def _random_lock(pid: int, random_generator: Random) -> threading.RLock:
    """Return the lock shared by every Cuid that draws from `random_generator` within process `pid`."""
    with _process_lock(pid):
        return _random_locks.setdefault((pid, id(random_generator)), threading.RLock())


class Cuid:
    """Configurable thread- and fork-safe CUID2 generator instance."""

    def __init__(
        self: Cuid,
        random_generator: Callable[[], Random] = SystemRandom,
        counter: Callable[[int], Callable[[], int]] = utils.create_counter,
        length: int = DEFAULT_LENGTH,
        fingerprint: FingerprintCallable = utils.create_fingerprint,
    ) -> None:
        """Initialize a Cuid generator that produces universally unique, base36-encoded strings.

        Parameters
        ----------
        random_generator : Callable[[], "Random"], default=SystemRandom
            Factory callable returning the random number generator instance. Defaults to `random.SystemRandom`
            (`os.urandom`). Random bits are drawn with the instance's `.getrandbits(k)`. A generator without
            `.getrandbits(k)`, or whose class defines `.random()` but not `.getrandbits(k)` (such as a `random.Random`
            subclass overriding only `.random()`, the custom generator pattern described in the `random` module
            documentation), is drawn from with one `.random()` call per character. Called again in a forked child
            process (see Notes).
        counter : Callable[[int], Callable[[], int]], default=utils.create_counter
            The `counter` parameter is a callable that creates a counter returning an incremented value each time it
            is called. The `create_counter` function from the `utils` module is used by default. Called again with a
            new random starting value in a forked child process.
        length : int, default=DEFAULT_LENGTH (24)
            The length parameter is an integer that determines the length of the generated string.
            It has a default value of DEFAULT_LENGTH (24).
            A length value less than `MIN_LENGTH` (2) or greater than `BIG_LENGTH` (32 characters) will raise a
            ValueError.
        fingerprint : "FingerprintCallable", default=utils.create_fingerprint
            The "fingerprint" parameter is a callable function that generates a unique identifier. Called again in a
            forked child process; the default includes the child's `os.getpid()`.

        Raises
        ------
        ValueError
            If the length parameter is a boolean, less than `MIN_LENGTH` (2), or greater than `BIG_LENGTH` (32
            characters).
        TypeError
            If the length parameter is not an integer.

        Notes
        -----
        `generate()` may be called concurrently from multiple threads, including on free-threaded Python. When
        `random_generator` returns a `random.SystemRandom` instance and `counter` is the default, both of which are
        thread-safe on their own, no instance lock is taken. Otherwise, draws from the random generator and counter
        are serialized by a re-entrant lock, so a signal handler or finalizer that generates an ID on the same thread
        does not deadlock. Instances whose `random_generator` returns the same object share that lock.

        Each instance records the process ID that built its state. When `generate()` first runs in a different
        process, such as any `os.fork()` child (including pre-fork servers that fork without running Python's fork
        hooks), it builds a new random generator, counter, fingerprint, and (when one is used) lock once, by
        calling `random_generator`, `counter`, and `fingerprint` again before generating. If `random_generator`
        returns the same object as before the fork, its `seed()` method is called to reseed it from OS entropy; if it
        has no `seed()` method or `seed()` raises `NotImplementedError` or `TypeError`, that generator keeps the
        parent's stream, and IDs still differ by timestamp and, with the default `fingerprint`, by process ID.
        Fixed-seed factories (such as `functools.partial(random.Random, 42)`) give every process the same stream and
        are intended for deterministic single-process tests.

        `copy.deepcopy()` returns an independent generator: the three factories are shared by reference, other
        attributes (including `__slots__`) are deep-copied, and the random generator, counter, and fingerprint are
        built anew. If `random_generator` returns the same object again, the copy also shares its lock.
        """
        self._length: int = _validate_length(length)
        self._random_generator: Callable[[], Random] = random_generator
        self._counter_factory: Callable[[int], Callable[[], int]] = counter
        self._fingerprint_factory: FingerprintCallable = fingerprint
        self._pending_source: _StateSource | None = None
        self._state: _GeneratorState = self._create_state(self._create_source(os.getpid()), previous_random=None)

    def __deepcopy__(self: Cuid, memo: dict[int, object]) -> Cuid:
        """Return an independent generator that never clones the lock, random generator state, or counter."""
        pid: int = os.getpid()
        previous_state: _GeneratorState = self._state
        previous_random: Random | None = previous_state.random if previous_state.pid != pid else None
        clone = copy(self)
        memo[id(self)] = clone
        clone._pending_source = None  # noqa: SLF001
        clone._state = clone._create_state(clone._create_source(pid), previous_random=previous_random)  # noqa: SLF001
        # Preserve aliases to this instance's RNG (such as a SystemRandom stored in a subclass slot or dict).
        memo.setdefault(id(previous_state.random), clone._state.random)  # noqa: SLF001
        # The default state is the instance dict, or a (dict, slots) pair when a subclass has set __slots__ attributes.
        raw_state: object = object.__getstate__(self)
        attributes: dict[str, object] | None
        slots: dict[str, object]
        if isinstance(raw_state, tuple):
            attributes, slots = cast("tuple[dict[str, object] | None, dict[str, object]]", raw_state)
        else:
            attributes = cast("dict[str, object] | None", raw_state)
            slots = {}
        for name, value in {**(attributes or {}), **slots}.items():
            if name not in _SHARED_ON_DEEPCOPY:
                setattr(clone, name, deepcopy(value, memo))
        return clone

    def _current_state(self: Cuid) -> _GeneratorState:
        """Return the state for the current process, rebuilding it once on the first call after a fork."""
        while True:
            state: _GeneratorState = self._state
            pid: int = os.getpid()
            if state.pid == pid:
                return state
            with _process_lock(pid):
                state = self._state
                if state.pid == pid:
                    return state
                source: _StateSource | None = self._pending_source
                if source is None or source.pid != pid:
                    source = self._pending_source = self._create_source(pid)
            # Wait for the build lock only after releasing the process lock: the thread that holds a shared random
            # generator's lock may need the process lock, for example when its counter calls create_id().
            with source.build_lock:
                state = self._state
                if state.pid == pid:
                    return state
                if self._pending_source is not source:
                    continue
                try:
                    state = self._state = self._create_state(source, previous_random=state.random)
                finally:
                    self._pending_source = None
                return state

    def _create_source(self: Cuid, pid: int) -> _StateSource:
        """Create the random generator for process `pid` and find the locks that guard it."""
        random_generator: Random = self._random_generator()
        # SystemRandom draws are stateless os.urandom reads and create_counter locks internally, so the defaults
        # need no instance lock; any other generator or counter may keep unsynchronized state.
        needs_lock: bool = (
            type(random_generator) is not SystemRandom or self._counter_factory is not utils.create_counter
        )
        lock: threading.RLock | None = _random_lock(pid, random_generator) if needs_lock else None
        return _StateSource(pid=pid, random=random_generator, lock=lock, build_lock=lock or threading.RLock())

    def _create_state(self: Cuid, source: _StateSource, previous_random: Random | None) -> _GeneratorState:
        """Build the counter and fingerprint, reseeding a random generator that was reused from before a fork."""
        random_generator: Random = source.random
        # Another instance may already be drawing from a reused random generator.
        with source.build_lock:
            if random_generator is previous_random:
                with suppress(AttributeError, NotImplementedError, TypeError):
                    random_generator.seed()
            return _GeneratorState(
                pid=source.pid,
                lock=source.lock,
                random=random_generator,
                draw=utils._letter_and_entropy_source(random_generator),  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                counter=self._counter_factory(
                    utils._create_initial_count(random_generator),  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                ),
                fingerprint=self._fingerprint_factory(random_generator=random_generator),
            )

    def generate(self: Cuid, length: int | None = None) -> str:
        """Generate a universally unique, base36-encoded string with a specified length.

        Parameters
        ----------
        length : int, optional
            The length parameter is an optional integer value that specifies the length of the generated string.
            If it is not provided, the default length value provided during class initialization is used.
            A length value less than `MIN_LENGTH` (2) or greater than `BIG_LENGTH` (32 characters) will raise a
            ValueError.

        Returns
        -------
        str
            Starts with a single, random letter, followed by a hash. The hash is generated using a combination of
            the current time in base 36, a random salt, a base 36 counter, and a system fingerprint.
            The returned string has exactly `length` characters.

        Raises
        ------
        ValueError
            If the length parameter is a boolean, less than `MIN_LENGTH` (2), or greater than `BIG_LENGTH` (32
            characters).
        TypeError
            If the length parameter is not an integer.
        """
        return self._generate(self._length if length is None else _validate_length(length))

    def _generate(self: Cuid, resolved_length: int) -> str:
        state: _GeneratorState = self._current_state()
        lock: threading.RLock | None = state.lock
        if lock is None:
            first_letter, salt = state.draw(resolved_length)
            count = state.counter()
        else:
            with lock:
                first_letter, salt = state.draw(resolved_length)
                count = state.counter()

        base36_count: str = utils.base36_encode(count)
        base36_time: str = utils.base36_encode(time.time_ns())
        hash_input: str = base36_time + salt + base36_count + state.fingerprint

        return first_letter + utils._create_hash_slice(  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            hash_input,
            1,
            resolved_length,
        )

    is_cuid: ClassVar[IsCuidCallable] = staticmethod(is_cuid)


_default_generator: Cuid | None = None


def create_id(length: int | None = None) -> str:
    """Generate a CUID2 string using the thread- and fork-safe module-level lazy default generator.

    Parameters
    ----------
    length : int, optional
        The optional length of the generated CUID2 string. Defaults to `DEFAULT_LENGTH` (24) when omitted.
        A length value less than `MIN_LENGTH` (2) or greater than `BIG_LENGTH` (32 characters) will raise a ValueError.

    Returns
    -------
    str
        A collision-resistant, base36-encoded CUID2 identifier starting with a lowercase ASCII letter.

    Raises
    ------
    ValueError
        If the length parameter is a boolean, less than `MIN_LENGTH` (2), or greater than `BIG_LENGTH` (32 characters).
    TypeError
        If the length parameter is not an integer.
    """
    global _default_generator  # noqa: PLW0603
    resolved_length: int = DEFAULT_LENGTH if length is None else _validate_length(length)
    generator = _default_generator
    if generator is None:
        with _process_lock(os.getpid()):
            generator = _default_generator
            if generator is None:
                generator = Cuid()
                _default_generator = generator
    return generator._generate(resolved_length)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]


def cuid_wrapper(length: int = DEFAULT_LENGTH) -> Callable[[], str]:
    """Wrap `create_id` in `functools.partial` and return a callable that generates a CUID string.

    Parameters
    ----------
    length : int, default=DEFAULT_LENGTH (24)
        The length parameter is an integer that determines the length of the generated string.
        It has a default value of DEFAULT_LENGTH (24).
        A length value less than `MIN_LENGTH` (2) or greater than `BIG_LENGTH` (32 characters) will raise a ValueError.

    Returns
    -------
    Callable[[], str]
        A `functools.partial(create_id, length=length)` callable that generates a CUID string.

    Raises
    ------
    ValueError
        If the length parameter is a boolean, less than `MIN_LENGTH` (2), or greater than `BIG_LENGTH` (32 characters).
    TypeError
        If the length parameter is not an integer.
    """
    return partial(create_id, length=_validate_length(length))
