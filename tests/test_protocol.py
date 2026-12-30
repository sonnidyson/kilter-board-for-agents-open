import pytest

from kilter_board import protocol as p


def check(total: int) -> int:
    return ~total & 0xFF


def test_one_led_api_3():
    assert list(p.encode([(300, "00FF00")], 3)) == [1, 4, check(84 + 44 + 1 + 28), 2, 84, 44, 1, 28, 3]


def test_one_led_api_2():
    assert list(p.encode([(300, "00FF00")], 2)) == [1, 3, check(80 + 44 + 49), 2, 80, 44, 49, 3]


def test_empty_message_clears_the_board():
    assert list(p.encode([], 3)) == [1, 1, check(84), 2, 84, 3]


def split(data: bytes) -> list[bytes]:
    out = []
    while data:
        assert data[0] == 1 and data[3] == 2 and data[data[1] + 4] == 3
        payload = data[4 : data[1] + 4]
        assert data[2] == check(sum(payload))
        out.append(payload)
        data = data[data[1] + 5 :]
    return out


@pytest.mark.parametrize(("n", "commands"), [(84, [84]), (85, [82, 83]), (100, [82, 83]), (200, [82, 81, 83])])
def test_long_messages_are_split(n, commands):
    payloads = split(p.encode([(i, "FF00FF") for i in range(n)], 3))
    assert [x[0] for x in payloads] == commands
    leds = b"".join(x[1:] for x in payloads)
    assert [leds[i] | leds[i + 1] << 8 for i in range(0, len(leds), 3)] == list(range(n))
    assert max(len(x) for x in payloads) <= 255


def test_led_out_of_range():
    with pytest.raises(ValueError):
        p.encode([(1024, "00FF00")], 2)
    with pytest.raises(ValueError):
        p.encode([(70000, "00FF00")], 3)


@pytest.mark.parametrize(
    ("name", "level"), [("Kilter Board#123@3", 3), ("Kilter Board#123@2", 2), ("Kilter Board#123", 2), ("", 3), ("X@4", 3)]
)
def test_api_level(name, level):
    assert p.api_level(name) == level


def test_chunks_join_back_up():
    data = bytes(range(256))
    assert b"".join(p.chunks(data)) == data
    assert {len(c) for c in p.chunks(data)[:-1]} == {20}
