import httpx
import pytest
from migrator.client import CrmClient, ApiError


def make(handler, **kw):
    sleeps = []
    return CrmClient(httpx.Client(transport=httpx.MockTransport(handler), base_url="http://x"), sleep=sleeps.append, **kw), sleeps


def test_retries_503_then_succeeds_with_backoff():
    calls = []
    def h(req):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(201, json={"id": "1"})
    c, sleeps = make(h)
    assert c.create("contacts", {"email": "a@b.co"})["id"] == "1"
    assert c.stats["retries"] == 2 and len(sleeps) == 2 and sleeps[1] > sleeps[0]


def test_honours_retry_after_on_429():
    n = []
    def h(req):
        n.append(1)
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(n) == 1 else httpx.Response(200, json={"id": "1"})
    c, sleeps = make(h)
    c.get("contacts", "1")
    assert 7 <= sleeps[0] < 7.2 and c.stats["rate_limited"] == 1


def test_gives_up_after_max_attempts():
    c, sleeps = make(lambda r: httpx.Response(503), max_attempts=4)
    with pytest.raises(ApiError) as e:
        c.get("contacts", "1")
    assert e.value.status == 503 and e.value.attempts == 4 and len(sleeps) == 3


@pytest.mark.parametrize("code", [400, 404, 409])
def test_client_errors_are_not_retried(code):
    n = []
    def h(req):
        n.append(1)
        return httpx.Response(code, json={"message": "nope"})
    c, sleeps = make(h)
    with pytest.raises(ApiError) as e:
        c.get("contacts", "1")
    assert e.value.status == code and len(n) == 1 and not sleeps


def test_network_errors_are_retried():
    n = []
    def h(req):
        n.append(1)
        if len(n) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={})
    c, _ = make(h)
    c.get("contacts", "1")
    assert c.stats["network_errors"] == 1
