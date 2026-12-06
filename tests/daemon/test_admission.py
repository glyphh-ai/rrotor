import asyncio

import pytest

from rrotord.admission import Admission
from rrotord.errors import RrotorError


async def hold(admission: Admission, address: str, started: list[str], gate: asyncio.Event) -> None:
    async with admission.one(address):
        started.append(address)
        await gate.wait()


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_calls_start_at_once_while_there_is_room_and_give_it_back() -> None:
    admission = Admission(2)
    async with admission.one("a"), admission.one("b"):
        assert admission.by == {"a": 1, "b": 1} and admission.total == 2
    assert admission.by == {} and admission.queued == 0
    with pytest.raises(ValueError, match="failed"):
        async with admission.one("a"):  # a call that fails still gives its place back
            raise ValueError("failed")
    assert admission.total == 0


async def test_past_the_room_calls_wait_in_line_and_addresses_take_turns() -> None:
    admission = Admission(1, per_address=1)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    waiting = [asyncio.create_task(hold(admission, x, started, gate)) for x in ("a", "a", "b")]
    await settle()
    assert started == ["a"] and admission.queued == 3
    gate.set()
    await asyncio.gather(first, *waiting)
    assert started == ["a", "a", "b", "a"]  # b's turn came before a's second waiting call


async def test_an_address_running_all_it_may_lets_the_next_address_in() -> None:
    admission = Admission(3, per_address=1)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    more = [asyncio.create_task(hold(admission, x, started, gate)) for x in ("a", "b")]
    await settle()
    assert started == ["a", "b"] and admission.queued == 1  # a's second waits; b, behind it, did not
    gate.set()
    await asyncio.gather(first, *more)


async def test_a_full_line_and_a_long_wait_are_busy() -> None:
    admission = Admission(1, per_address=1, waiting=2, wait=0.05)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    line = [asyncio.create_task(hold(admission, x, started, gate)) for x in ("b", "c")]
    await settle()
    with pytest.raises(RrotorError, match="too many are waiting") as full:
        async with admission.one("d"):
            pass
    assert full.value.code == "E_BUSY" and full.value.status == 503 and full.value.headers == {"Retry-After": "5"}
    for task in line:
        with pytest.raises(RrotorError, match="the wait ran out"):
            await task
    assert admission.queued == 0
    gate.set()
    await first


async def test_one_address_cannot_fill_the_line() -> None:
    admission = Admission(1, per_address=1)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    line = [asyncio.create_task(hold(admission, "a", started, gate)) for _ in range(2)]
    await settle()
    with pytest.raises(RrotorError, match="enough calls waiting"):
        async with admission.one("a"):
            pass
    gate.set()
    await asyncio.gather(first, *line)


async def test_a_visitor_gone_while_waiting_leaves_the_line() -> None:
    admission = Admission(1)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    gone = asyncio.create_task(hold(admission, "b", started, gate))
    await settle()
    gone.cancel()
    with pytest.raises(asyncio.CancelledError):
        await gone
    assert admission.queued == 0 and "b" not in admission.line
    gate.set()
    await first
    assert admission.total == 0


async def test_one_of_an_addresss_two_waiting_calls_gone_leaves_the_other_in_line() -> None:
    admission = Admission(1, per_address=2)
    gate, started = asyncio.Event(), list[str]()
    first = asyncio.create_task(hold(admission, "a", started, gate))
    await settle()
    gone, stays = (asyncio.create_task(hold(admission, "b", started, gate)) for _ in range(2))
    await settle()
    gone.cancel()
    with pytest.raises(asyncio.CancelledError):
        await gone
    assert admission.queued == 1
    gate.set()
    await asyncio.gather(first, stays)
    assert started == ["a", "b"]


async def test_an_address_running_two_gives_back_one_at_a_time() -> None:
    admission = Admission(2, per_address=2)
    async with admission.one("a"):
        async with admission.one("a"):
            assert admission.by == {"a": 2}
        assert admission.by == {"a": 1}


async def test_let_in_just_as_it_stopped_waiting_gives_its_place_back() -> None:
    admission = Admission(1)
    turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    admission._take("b")
    turn.set_result(None)
    admission._leave("b", turn)
    assert admission.total == 0
    other: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    admission._leave("c", other)  # not in line at all
    assert other.cancelled()


async def test_addresses_are_counted_by_their_key() -> None:
    admission = Admission(1, key=lambda a: a.split(":")[0])
    async with admission.one("10.0.0.1:1"):
        assert admission.by == {"10.0.0.1": 1}
