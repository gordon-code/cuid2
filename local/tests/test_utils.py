from __future__ import annotations

import math
import os
import random
import string
import sys
import threading
import time
from hashlib import sha3_512
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cuid2 import Cuid, utils

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType
    from typing import Any
    from unittest.mock import Mock


class _LowBitStuckRandom(random.Random):
    """Test PRNG whose lowest 64 bits are permanently stuck at zero."""

    def getrandbits(self: _LowBitStuckRandom, k: int) -> int:
        return super().getrandbits(k) & ~((1 << 64) - 1)


class _RandomOnlyRandom(random.Random):
    """xorshift64 core generator plugged in the way the `random` docs describe: random() and state, no getrandbits.

    Its overridden seed() never seeds the inherited Mersenne Twister, so the inherited getrandbits() ignores this
    generator.
    """

    def seed(self: _RandomOnlyRandom, a: object = None, version: int = 2) -> None:  # noqa: ARG002
        self._xorshift = a if isinstance(a, int) and a > 0 else 0x9E3779B97F4A7C15

    def random(self: _RandomOnlyRandom) -> float:
        x = self._xorshift
        x ^= (x << 13) & 0xFFFFFFFFFFFFFFFF
        x ^= x >> 7
        x ^= (x << 17) & 0xFFFFFFFFFFFFFFFF
        self._xorshift = x
        return (x >> 11) / 9007199254740992.0

    def getstate(self: _RandomOnlyRandom) -> tuple[int]:
        return (self._xorshift,)

    def setstate(self: _RandomOnlyRandom, state: tuple[int]) -> None:  # type: ignore[override]
        (self._xorshift,) = state


class TestBase36Encode:
    #  Tests that the function returns "0" when given the number 0
    def test_zero_returns_0(self: TestBase36Encode) -> None:
        assert utils.base36_encode(0) == "0"

    #  Tests that the function raises a ValueError when given a negative number
    def test_negative_number_raises_value_error(self: TestBase36Encode) -> None:
        with pytest.raises(ValueError, match=r"Cannot encode negative integers\."):
            utils.base36_encode(-1)

    #  Tests that the function can handle the maximum value for an integer
    def test_max_int(self: TestBase36Encode) -> None:
        assert utils.base36_encode(2147483647) == "zik0zj"

    #  Tests that the function returns a string consisting only of lowercase letters and digits
    def test_returns_lowercase_letters_and_digits(self: TestBase36Encode) -> None:
        encoded_string = utils.base36_encode(123456789)
        assert all(c in string.digits + string.ascii_lowercase for c in encoded_string)

    #  Tests that the function can handle a large prime number
    def test_large_prime_number(self: TestBase36Encode) -> None:
        assert utils.base36_encode(982451653) == "g8xcjp"

    #  Tests that the function can handle a large composite number
    def test_large_composite_number(self: TestBase36Encode) -> None:
        assert utils.base36_encode(999999999) == "gjdgxr"

    #  Tests that the function can handle a large power of 2
    def test_large_power_of_2(self: TestBase36Encode) -> None:
        assert utils.base36_encode(2**50) == "b33j9ynrb4"

    #  Tests that the function can handle a large power of 10
    def test_large_power_of_10(self: TestBase36Encode) -> None:
        assert utils.base36_encode(10**50) == "1ku3a4pjfxx2nd2gl07gtqboljenwn75s"

    #  Tests the performance of the function for very large numbers
    def test_performance_for_very_large_numbers(self: TestBase36Encode) -> None:
        assert (
            utils.base36_encode(2**10000)
            == "2kqaqr9n8eopgtn6k95g23riodx51p4o3jwyma480okqkygdk2cn232qvv2svfuvbzb5dy9yeoqceom839h5k1yzf6izbx3rnrjx4pfili0r67ebjqnjhwqevgboilk8yf8ueh7pnd28hk2xttyvgmiqcew98grghfhqz4xe93yiifh69uh4kxt2ld4ba87izsm9u323ekhjh37k5tsyn9of1gds6lzq526i1r3f70gd74z9ni2b2ej456p7frfijzu9hpdkw1vpsuwds7zpbr7uwcu2qbb0o9djiehjcltlpptcqg19sxajz8vyffjeuajmdew0q9j9h7ovpgmyat92n3rx0fgfsu4kluaoi146z5v1t00q073fe6f6ijdue1g06lvqx9ijmezax2tooljo5c362eil7nkkz91d0n5ghfe1rhofsyujw4209klyhjzcu10ycc0oc19pq7sqo1ugs10ym59phjo752siiuj56z2yns5dtodwff92we0a9sgho98t2jgqtgiwilmcmksi5aighqi8h5pxsvyc6owrans06be91u2gtwi43s3i46rjkvpn85xzco0dgwfzzp8hto1axij5w3j69snadxvc0ed3971r936qzc0cyou95081lvplzcrid76kf8wbm68tj3zv4j9fj4dnl19etn1koc3hx8eixx85uda4rv92j3dl0ib8ixgeywnjmivv3kmich1balqsp1hd4b88r7aephwoc9uphu9u2eorlvjmquvqziuu7w1usbf3lmdx289lkdeyecnymd88xlb7thrlmxvzjlmnxfjzmqcnaie4sfz81mlqq6n48b4vdkh7gimhfy9rddxdy3fi2faochb1cnikvkwdz02qa5v9p3l7cnzhxqwhrqdhrcawfl2lbzvs26uzf2fyj2u5i7gv750aitt8drg8md9i551u8hpaw28r1p3qi29soq8d2iakhw2ezzeux71zlex537kgs18lgk56nw1gbrk00oqowzb5t117bvgp6221nr5slvxz3ozr2gqdzume9xuqpeeza98qd009p50qkmghyb3tqsyhmo72h9ptv98w6dh1vwrja2oa5lfi2ei234f2haziqh3jp0v8vv40tur6cydgv8dohm20yurg6gymgjgm3pb8q2hf57hxioeiyild50rersbfumcyc4ij5nhxavlg5s976mkphr0wurzuri1uk44vmrw6w3mftfozkxvo14aii0xct1t6czu9w9njatnx9igw51aqy3c7rjz7vugf0yzlo6t61a72ddp7lrd9ymgyca271cr17f16fojq5g688h6rgxg1hhb5zzedw23723s93mai3f603gd4utc7levfzpdhqt7l7t4b70efvq029zofoqrzgno8bpyg5vgz12jdun0of0ua47zzpa7wk0psnrq0yal1isbf6hbnlvfundz2hbrl4mfxnxxgobkv2jyaag9872k45x8uwau1mlzx8xhtc43829wyauwejfqifs4em5ipgih0ypn8bfjyq6b3blevcmrostiqldnqa7znph1zfm7xdjmhghmx57qit1ojxjkjliendm98redq1xtai822suagwdzhq1y8kf523m0nslhvjomttuydoqqe6pr5rf76aqe3pwx6pmcrub3gmvg6scojyjj4o429qjpzjsehoqe8y6rivp7i904dricmv1l75cfomy5x92cd34m7r8k886i7o58krwj5257b9wfq7dcj4mwq76vctcezae4v8jtz29fsjl2lbjqhxfjb8itp6x89ems9fga26i7t7zl5njmbqtp2jt9ommmhiz3ty7izh9gk5dxr26n9bz6j3swbu980hfd9v0vbdrn72ra3eiawckwkvhmdgfpi12cjamr0jf22jf268sg"  # noqa: E501
        )


class TestCreateEntropy:
    #  Tests that create_entropy returns a string of expected length and only contains characters
    #  from base36 alphabet when given a valid instance of Random and a positive length
    def test_create_entropy_happy(self: TestCreateEntropy, mocker: Mock) -> None:
        # Happy path test
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random, length=4)
        assert len(result) == 4
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy defaults to length 4 when length is omitted
    def test_create_entropy_default_length(self: TestCreateEntropy, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random)
        assert len(result) == 4
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy raises a ValueError when given a valid instance of Random and a length of 0
    def test_create_entropy_zero_length(self: TestCreateEntropy, mocker: Mock) -> None:
        # Edge case test with length = 0
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        with pytest.raises(ValueError, match=r"Cannot create entropy without a length >= 1\."):
            utils.create_entropy(mock_random, length=0)
        assert mock_random.getrandbits.call_count == 0

    #  Tests that create_entropy raises a ValueError when given a valid instance of Random and a negative length
    def test_create_entropy_negative_length(self: TestCreateEntropy, mocker: Mock) -> None:
        # Edge case test with negative length
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        with pytest.raises(ValueError, match=r"Cannot create entropy without a length >= 1\."):
            utils.create_entropy(mock_random, length=-1)
        assert mock_random.getrandbits.call_count == 0

    #  Tests that create_entropy raises an AttributeError when given an invalid instance of Random
    def test_create_entropy_invalid_random_generator(self: TestCreateEntropy) -> None:
        # Edge case test with invalid random generator
        with pytest.raises(AttributeError):
            utils.create_entropy("not a random generator")  # type: ignore[arg-type]

    #  Tests that create_entropy returns a string of expected length when given a
    #  valid instance of Random and a length of 36 (one character per base36 digit)
    def test_create_entropy_length_max(self: TestCreateEntropy, mocker: Mock) -> None:
        # Happy path test with length = 36
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random, length=36)
        assert len(result) == 36
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy returns a string of length 1 when given a valid instance of Random and a length of 1
    def test_create_entropy_length_one(self: TestCreateEntropy, mocker: Mock) -> None:
        # Happy path test with length = 1
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random, length=1)
        assert len(result) == 1
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy returns a string of expected length when given a valid instance of
    #  Random and a length greater than len(_POWERS_OF_36) - 1 (100)
    def test_create_entropy_length_greater_than_max(self: TestCreateEntropy, mocker: Mock) -> None:
        # Edge case test with length > 100 so both arms of length < len(_POWERS_OF_36) are covered
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random, length=101)
        assert len(result) == 101
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy returns a string of expected length when given a valid instance of
    #  Random and a length of 10
    def test_create_entropy_length_between_1_and_max(self: TestCreateEntropy, mocker: Mock) -> None:
        # Happy path test with length = 10
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        result = utils.create_entropy(mock_random, length=10)
        assert len(result) == 10
        assert all(c in string.digits + string.ascii_lowercase for c in result)
        assert mock_random.getrandbits.call_count == 1

    #  Tests that create_entropy indexes BASE36_ALPHABET directly without calling base36_encode
    def test_create_entropy_does_not_call_base36_encode(self: TestCreateEntropy, mocker: Mock) -> None:
        spy = mocker.spy(utils, "base36_encode")
        mock_random = mocker.Mock()
        draw_bits = (36**4).bit_length() + 64
        mock_random.getrandbits.return_value = ((int("iiii", 36) << draw_bits) + 36**4 - 1) // 36**4
        assert utils.create_entropy(mock_random, length=4) == "iiii"
        assert spy.call_count == 0
        assert mock_random.getrandbits.call_count == 1


class TestCreateFingerprint:
    #  Tests that create_fingerprint returns a string of length BIG_LENGTH when valid fingerprint data is provided
    def test_create_fingerprint_with_valid_data(self: TestCreateFingerprint, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        fingerprint_data = "test_data"
        expected_length = utils.BIG_LENGTH

        result = utils.create_fingerprint(random_generator=mock_random, fingerprint_data=fingerprint_data)

        assert len(result) == expected_length

    #  Tests that create_fingerprint generates valid fingerprint data when no fingerprint data is provided
    def test_create_fingerprint_with_empty_fingerprint_data(self: TestCreateFingerprint, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        expected_length = utils.BIG_LENGTH

        result = utils.create_fingerprint(random_generator=mock_random)

        assert len(result) == expected_length

    #  Tests that create_fingerprint generates valid fingerprint data when the hostname is empty
    def test_create_fingerprint_with_empty_hostname(self: TestCreateFingerprint, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        mocker.patch("socket.gethostname", return_value="")
        expected_length = utils.BIG_LENGTH

        result = utils.create_fingerprint(random_generator=mock_random)

        assert len(result) == expected_length

    #  Tests that create_fingerprint generates valid fingerprint data when the env variables are empty
    def test_create_fingerprint_with_empty_env_variables(self: TestCreateFingerprint, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        mocker.patch.dict(os.environ, {})
        expected_length = utils.BIG_LENGTH

        result = utils.create_fingerprint(random_generator=mock_random)

        assert len(result) == expected_length

    #  Tests that create_fingerprint ignores invalid data types are provided as input
    def test_create_fingerprint_with_invalid_data_types(self: TestCreateFingerprint, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        draw_bits = (36**32).bit_length() + 64
        mock_random.getrandbits.return_value = ((int("i" * 32, 36) << draw_bits) + 36**32 - 1) // 36**32
        non_string_data: int = 123
        fingerprint = utils.create_fingerprint(
            random_generator=mock_random,
            fingerprint_data=non_string_data,  # type: ignore[arg-type]
        )

        assert fingerprint == "ang0xqpl1depi0z4yaigbr4lh6bhc4gr"

    #  Tests that create_fingerprint raises an exception when the random generator is not provided
    def test_create_fingerprint_with_missing_random_generator(self: TestCreateFingerprint) -> None:
        with pytest.raises(TypeError):
            utils.create_fingerprint()  # type: ignore[call-arg]

    #  Tests that create_fingerprint returns a string of length BIG_LENGTH even when the entropy
    #  generated by create_entropy is shorter than BIG_LENGTH
    def test_create_fingerprint_with_invalid_length(self: TestCreateFingerprint, mocker: Mock) -> None:
        # Mock the create_entropy function to return a string shorter than BIG_LENGTH
        mocker.patch("cuid2.utils.create_entropy", return_value="abc")
        # Call the function with a random generator
        fingerprint = utils.create_fingerprint(mocker.Mock(), "fingerprint_data")
        # Assert that the length of the fingerprint is equal to BIG_LENGTH
        assert len(fingerprint) == utils.BIG_LENGTH

    #  Tests that create_fingerprint generates valid fingerprint data when all fingerprint
    #  data, hostname, and env variables are empty
    def test_create_fingerprint_with_empty_hostname_and_empty_env_variables(
        self: TestCreateFingerprint,
        mocker: Mock,
    ) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        # Mock os.getpid() and socket.gethostname() to return empty strings
        mocker.patch("os.getpid", return_value="")
        mocker.patch("socket.gethostname", return_value="")
        # Call the function with a random generator
        fingerprint = utils.create_fingerprint(random_generator=mock_random)
        # Assert that the length of the fingerprint is equal to BIG_LENGTH
        assert len(fingerprint) == utils.BIG_LENGTH

    #  Tests that create_fingerprint raises an exception when the random generator is not available
    def test_create_fingerprint_with_unavailable_random_generator(self: TestCreateFingerprint) -> None:
        # Call the function with a None random generator
        with pytest.raises(AttributeError):
            utils.create_fingerprint(random_generator=None)  # type: ignore[arg-type]

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX byte environment required")
    def test_create_fingerprint_with_non_utf8_env_key(
        self: TestCreateFingerprint,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Tests that an environment variable name that is not valid UTF-8 does not break the default fingerprint."""
        monkeypatch.setenv(os.fsdecode(b"APP_\xff"), "1")
        assert len(utils.create_fingerprint(random.SystemRandom())) == utils.BIG_LENGTH


class TestCreateCounter:
    #  Tests that create_counter returns a function
    def test_create_counter_returns_function(self: TestCreateCounter) -> None:
        counter_func = utils.create_counter(0)
        assert callable(counter_func)

    #  Tests that the counter function increments the count variable
    def test_counter_increments_count(self: TestCreateCounter) -> None:
        counter_func = utils.create_counter(0)
        assert counter_func() == 1
        assert counter_func() == 2

    #  Tests that the counter function works correctly when count starts at a negative number
    def test_count_starts_at_negative_number(self: TestCreateCounter) -> None:
        counter_func = utils.create_counter(-10)
        assert counter_func() == -9
        assert counter_func() == -8

    #  Tests that the counter function works correctly when count is a large positive number
    def test_count_is_large_positive_number(self: TestCreateCounter) -> None:
        counter_func = utils.create_counter(1000000)
        assert counter_func() == 1000001
        assert counter_func() == 1000002

    #  Tests that the count variable is not modified outside the counter function
    def test_count_variable_not_modified_outside_function(self: TestCreateCounter) -> None:
        count = 0
        counter_func = utils.create_counter(count)
        assert counter_func() == 1
        assert count == 0

    #  Tests that multiple instances of the counter function can be created and called independently
    def test_multiple_instances_of_counter(self: TestCreateCounter) -> None:
        counter_func1 = utils.create_counter(0)
        counter_func2 = utils.create_counter(10)
        assert counter_func1() == 1
        assert counter_func2() == 11
        assert counter_func1() == 2
        assert counter_func2() == 12

    #  Tests that the returned value from the counter function is an integer
    def test_returned_value_is_integer(self: TestCreateCounter) -> None:
        counter = utils.create_counter(0)
        assert isinstance(counter(), int)

    #  Tests that create_counter returns a new instance of the counter function each time it is called
    def test_create_counter_returns_new_instance_each_time(self: TestCreateCounter) -> None:
        counter1 = utils.create_counter(0)
        counter2 = utils.create_counter(0)
        assert counter1 != counter2

    #  Tests that the count variable is not accessed outside the counter function
    def test_count_variable_not_accessed_outside_function(self: TestCreateCounter) -> None:
        counter = utils.create_counter(0)
        with pytest.raises(AttributeError):
            _ = counter.count  # type: ignore[attr-defined]

    def test_counter_thread_safety_barrier(self: TestCreateCounter) -> None:
        """Tests that 1,600,000 increments across 8 threads produce a contiguous, duplicate-free sequence.

        An unsynchronized counter on free-threaded Python returns roughly 320,000-380,000 unique values here.
        """
        counter = utils.create_counter(0)
        num_threads = 8
        increments_per_thread = 200_000
        barrier = threading.Barrier(num_threads)
        buckets: list[list[int]] = [[] for _ in range(num_threads)]

        def worker(index: int) -> None:
            barrier.wait()
            buckets[index] = [counter() for _ in range(increments_per_thread)]

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        combined = [val for bucket in buckets for val in bucket]
        total = num_threads * increments_per_thread
        assert len(combined) == total
        assert set(combined) == set(range(1, total + 1))
        assert counter() == total + 1

    def test_counter_thread_safety_forced_interleaving(self: TestCreateCounter) -> None:
        """Tests that the counter lock prevents lost updates even when addition yields the GIL."""

        class _YieldingInt(int):
            def __add__(self: _YieldingInt, other: int) -> _YieldingInt:
                time.sleep(0)
                return _YieldingInt(super().__add__(other))

        counter = utils.create_counter(_YieldingInt(0))
        num_threads = 8
        increments_per_thread = 25
        barrier = threading.Barrier(num_threads)
        buckets: list[list[int]] = [[] for _ in range(num_threads)]

        def worker(index: int) -> None:
            barrier.wait()
            buckets[index] = [int(counter()) for _ in range(increments_per_thread)]

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        combined = [val for bucket in buckets for val in bucket]
        total = num_threads * increments_per_thread
        assert set(combined) == set(range(1, total + 1))

    def test_counter_reentrant_call_on_same_thread_does_not_deadlock(self: TestCreateCounter) -> None:
        """Tests that the counter re-entered on the same thread (as from a signal handler) completes."""
        nested: list[int] = []
        counters: list[Callable[[], int]] = []

        class _ReentrantInt(int):
            def __add__(self: _ReentrantInt, other: int) -> _ReentrantInt:
                if not nested:
                    nested.append(0)
                    nested[0] = int(counters[0]())
                return _ReentrantInt(super().__add__(other))

        counters.append(utils.create_counter(_ReentrantInt(0)))
        outer: list[int] = []
        thread = threading.Thread(target=lambda: outer.append(int(counters[0]())), daemon=True)
        thread.start()
        thread.join(timeout=10)

        assert not thread.is_alive(), "re-entrant counter call deadlocked on the counter lock"
        assert len(outer) == 1
        assert nested[0] >= 1

    def test_counter_reentrant_calls_return_distinct_values(self: TestCreateCounter) -> None:
        """Tests that a call re-entered in the middle of an increment never returns the outer call's value."""
        nested: list[int] = []

        class _ReentrantInt(int):
            def __add__(self: _ReentrantInt, other: int) -> _ReentrantInt:
                if not nested:
                    nested.append(0)
                    nested[0] = int(counter())
                return _ReentrantInt(super().__add__(other))

        counter = utils.create_counter(_ReentrantInt(0))
        outer = int(counter())
        assert sorted([nested[0], outer, int(counter())]) == [1, 2, 3]

    def test_counter_reentered_at_any_instruction_returns_distinct_values(self: TestCreateCounter) -> None:
        """Tests that a signal handler calling the counter between any two bytecode instructions gets its own value."""

        def call_reentering_at(step: int) -> tuple[list[int], bool]:
            counter = utils.create_counter(0)
            values: list[int] = []
            remaining = step

            def trace(frame: FrameType, event: str, _arg: object) -> Callable[..., Any] | None:
                nonlocal remaining
                if frame.f_code is not counter.__code__:
                    return None
                frame.f_trace_opcodes = True
                if event == "opcode":
                    if remaining == 0:
                        values.append(counter())
                    remaining -= 1
                return trace

            previous_trace = sys.gettrace()
            sys._getframe().f_trace_opcodes = True  # Python 3.12 needs this before settrace() to emit opcode events
            sys.settrace(trace)
            try:
                outer = counter()
            finally:
                sys.settrace(previous_trace)
            reentered = bool(values)
            return [*values, outer, counter()], reentered

        step = 0
        while True:
            values, reentered = call_reentering_at(step)
            if not reentered:
                break
            assert sorted(values) == [1, 2, 3], f"re-entered at instruction {step}"
            step += 1
        assert step > 10

    def test_counter_never_acquires_lock_inherited_from_parent(self: TestCreateCounter, mocker: Mock) -> None:
        """Tests that a new process does not wait for a counter lock that a parent thread held at fork time."""
        holding = threading.Event()
        release = threading.Event()

        class _BlockingInt(int):
            def __add__(self: _BlockingInt, other: int) -> int:
                if not holding.is_set():
                    holding.set()
                    release.wait()
                return super().__add__(other)

        counter = utils.create_counter(_BlockingInt(0))
        holder = threading.Thread(target=counter, daemon=True)
        holder.start()
        assert holding.wait(timeout=10)
        values: list[int] = []
        try:
            mocker.patch("os.getpid", return_value=os.getpid() + 1)
            worker = threading.Thread(target=lambda: values.extend([counter(), counter()]), daemon=True)
            worker.start()
            worker.join(timeout=5)
            assert not worker.is_alive(), "counter blocked on a lock held at fork time"
        finally:
            release.set()
            holder.join(timeout=10)
        assert len(values) == 2
        assert values[1] == values[0] + 1


class TestFixedPointScalingAndHashSlice:
    @pytest.mark.parametrize("modulus", [26, 36, utils.INITIAL_COUNT_MAX, 36**24, 26 * 36**24])
    def test_scale_randbits_endpoints_and_midpoint(
        self: TestFixedPointScalingAndHashSlice,
        modulus: int,
    ) -> None:
        k = modulus.bit_length() + utils._OVERSAMPLE_BITS
        assert 1 << k >= (1 << 64) * modulus
        assert utils._scale_randbits(0, modulus, k) == 0
        assert utils._scale_randbits(1 << (k - 1), modulus, k) == modulus // 2
        assert utils._scale_randbits((1 << k) - 1, modulus, k) == modulus - 1

    def test_decode_letter_and_entropy_endpoints(self: TestFixedPointScalingAndHashSlice) -> None:
        k_fused = (len(utils.ASCII_LOWERCASE) * 36**24).bit_length() + utils._OVERSAMPLE_BITS

        def decode_draw(bits: int) -> tuple[str, str]:
            return utils._letter_and_entropy_via_getrandbits(lambda k: bits if k == k_fused else -1, 24)

        assert decode_draw(0) == ("a", "0" * 24)
        assert decode_draw(1 << (k_fused - 1))[0] == "n"
        assert decode_draw((1 << k_fused) - 1) == ("z", "z" * 24)

    def test_low_bit_stuck_random_immunity(self: TestFixedPointScalingAndHashSlice) -> None:
        rng = _LowBitStuckRandom(42)
        k_fused = (len(utils.ASCII_LOWERCASE) * 36**24).bit_length() + utils._OVERSAMPLE_BITS
        assert rng.getrandbits(k_fused) % 4 == 0

        assert {utils._letter_and_entropy_via_getrandbits(rng.getrandbits, 24)[0] for _ in range(500)} == set(
            utils.ASCII_LOWERCASE,
        )

        rng_entropy = _LowBitStuckRandom(42)
        entropy_draws = [utils.create_entropy(rng_entropy, 24) for _ in range(500)]
        for position in range(24):
            assert {draw[position] for draw in entropy_draws} == set(utils.BASE36_ALPHABET), position

        rng_counter = _LowBitStuckRandom(42)
        assert {utils._create_initial_count(rng_counter) % 2 for _ in range(500)} == {0, 1}

        cuid = Cuid(random_generator=lambda: _LowBitStuckRandom(42))
        assert {cuid.generate()[0] for _ in range(500)} == set(utils.ASCII_LOWERCASE)

    @pytest.mark.parametrize("boundary_int", [0, 36**98 - 1, 36**98, 36**99, (1 << 512) - 1])
    @pytest.mark.parametrize("length", [1, utils.BIG_LENGTH])
    def test_create_hash_slice_branches(
        self: TestFixedPointScalingAndHashSlice,
        mocker: Mock,
        boundary_int: int,
        length: int,
    ) -> None:
        assert not hasattr(utils, "sha512")
        mock_hash = mocker.Mock()
        mock_hash.digest.return_value = boundary_int.to_bytes(64, byteorder="big")
        mock_sha3 = mocker.patch("cuid2.utils.sha3_512", return_value=mock_hash)

        full_hash = utils.base36_encode(boundary_int)[1:]
        assert utils._create_hash_slice("boundary", 0, length) == full_hash[:length]
        assert utils._create_hash_slice("boundary", 1, length) == full_hash[1:length]
        assert mock_sha3.call_count == 2

    def test_create_letter_and_create_hash_not_exported(self: TestFixedPointScalingAndHashSlice) -> None:
        assert not hasattr(utils, "create_letter")
        assert not hasattr(utils, "_LETTER_DRAW_BITS")
        assert not hasattr(utils, "create_hash")


class _LowResolutionRandom(random.Random):
    """random()-only generator whose floats have 8 bits of resolution (a valid, if coarse, random() contract)."""

    def random(self: _LowResolutionRandom) -> float:
        return math.floor(super().random() * 256) / 256


def _per_character_letter(draw: Callable[[], float]) -> str:
    """Reference letter draw: one floor(random() * 26) call."""
    return utils.ASCII_LOWERCASE[math.floor(draw() * len(utils.ASCII_LOWERCASE))]


def _per_character_salt(draw: Callable[[], float], length: int) -> str:
    """Reference salt draw: one floor(random() * 36) call per character, in order."""
    return "".join(utils.BASE36_ALPHABET[math.floor(draw() * utils.BASE36_RADIX)] for _ in range(length))


class TestRandomOnlyGenerators:
    def test_uses_random_only_follows_nearest_definition(self: TestRandomOnlyGenerators, mocker: Mock) -> None:
        class _InheritsRandomOnly(_RandomOnlyRandom):
            pass

        class _AddsGetrandbits(_RandomOnlyRandom):
            def getrandbits(self: _AddsGetrandbits, k: int) -> int:
                return k

        assert utils._uses_random_only(_RandomOnlyRandom())
        assert utils._uses_random_only(_InheritsRandomOnly())
        duck_typed = SimpleNamespace(random=random.Random(1).random)  # noqa: S311
        assert utils._uses_random_only(duck_typed)  # type: ignore[arg-type]
        assert utils._uses_random_only(mocker.Mock(spec=["random", "seed"]))
        assert not utils._uses_random_only(_AddsGetrandbits())
        assert not utils._uses_random_only(random.Random())  # noqa: S311
        assert not utils._uses_random_only(random.SystemRandom())
        assert not utils._uses_random_only(_LowBitStuckRandom())
        assert not utils._uses_random_only(mocker.Mock())

    def test_mock_with_getrandbits_never_calls_random(self: TestRandomOnlyGenerators, mocker: Mock) -> None:
        mock_random = mocker.Mock()
        mock_random.getrandbits.side_effect = lambda k: 1 << (k - 1)
        assert len(Cuid(random_generator=lambda: mock_random).generate()) == utils.DEFAULT_LENGTH
        mock_random.random.assert_not_called()

    @pytest.mark.parametrize("rng_type", [_RandomOnlyRandom, _LowResolutionRandom])
    @pytest.mark.parametrize("length", [1, 4, 24, utils.BIG_LENGTH])
    def test_random_only_draws_match_per_character_reference(
        self: TestRandomOnlyGenerators,
        rng_type: type[random.Random],
        length: int,
    ) -> None:
        for seed in range(1, 51):
            reference = rng_type(seed).random
            expected = (_per_character_letter(reference), _per_character_salt(reference, length))
            assert utils._letter_and_entropy_via_random(rng_type(seed), length) == expected

            assert utils._letter_via_random(rng_type(seed)) == _per_character_letter(rng_type(seed).random)
            assert utils.create_entropy(rng_type(seed), length) == _per_character_salt(rng_type(seed).random, length)
            expected_count = math.floor(rng_type(seed).random() * utils.INITIAL_COUNT_MAX)
            assert utils._create_initial_count(rng_type(seed)) == expected_count

    def test_out_of_range_random_fails_or_wraps_per_character(self: TestRandomOnlyGenerators, mocker: Mock) -> None:
        # 1.0 and negative random() values index the alphabet per character: IndexError, or a wrap within that
        # character only (never a carry or borrow into neighbouring characters).
        rng = mocker.Mock(spec=["random"])
        rng.random.side_effect = [0.5, 0.5, 1.0, 0.1, 0.2]  # initial counter, letter, then the salt characters
        cuid = Cuid(random_generator=lambda: rng, length=4, fingerprint=lambda random_generator: "fp")  # noqa: ARG005
        with pytest.raises(IndexError):
            cuid.generate()
        rng.random.side_effect = [0.0, -0.01, 0.2, 0.3]
        assert utils._letter_and_entropy_via_random(rng, 3) == ("a", "z7a")

    def test_low_resolution_random_keeps_full_salt_entropy(self: TestRandomOnlyGenerators) -> None:
        rng = _LowResolutionRandom(3)
        salts = [utils.create_entropy(rng, 24) for _ in range(2000)]
        assert len(set(salts)) == len(salts)
        for position in range(24):
            assert {salt[position] for salt in salts} == set(utils.BASE36_ALPHABET), position

    def test_cuid_with_random_only_generator_matches_per_character_reference(
        self: TestRandomOnlyGenerators,
        mocker: Mock,
    ) -> None:
        time_ns = 1627584000000000000
        mocker.patch("time.time_ns", return_value=time_ns)
        cuid = Cuid(random_generator=lambda: _RandomOnlyRandom(7), fingerprint=lambda random_generator: "fp")  # noqa: ARG005

        reference = _RandomOnlyRandom(7).random
        start_count = math.floor(reference() * utils.INITIAL_COUNT_MAX)
        letter = _per_character_letter(reference)
        salt = _per_character_salt(reference, 24)
        hash_input = utils.base36_encode(time_ns) + salt + utils.base36_encode(start_count + 1) + "fp"
        expected_tail = utils.base36_encode(int.from_bytes(sha3_512(hash_input.encode()).digest(), "big"))[2:25]
        assert cuid.generate() == letter + expected_tail

        varied = Cuid(random_generator=_RandomOnlyRandom)
        assert {varied.generate()[0] for _ in range(500)} == set(utils.ASCII_LOWERCASE)
