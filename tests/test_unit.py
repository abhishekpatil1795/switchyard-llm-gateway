import pytest
from pydantic import ValidationError

from gateway.main import Breaker, Chat, parse_usage


def test_half_open():
    b = Breaker()
    for _ in range(3):
        b.finish(b.enter(), False)
    b.finish(0, True)
    assert b.enter() is None
    b.until = 1
    probe = b.enter()
    assert probe is not None and b.enter() is None
    b.finish(probe, True)
    assert b.enter() is not None


@pytest.mark.parametrize("count", [True, 0, 4097, "12"])
def test_limits(count):
    with pytest.raises(ValidationError):
        Chat(messages=[dict(role="user", content="hello")], max_tokens=count)


def test_negative_usage():
    with pytest.raises(ValueError):
        parse_usage({"usage": {"prompt_tokens": -1, "completion_tokens": 1}})
