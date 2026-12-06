"""CRM API client with retries. Retries only what is safe to retry.

Retried: 429, 502, 503, 504 and network errors, with exponential backoff and jitter, honouring Retry-After.
Not retried: 400/404/409, which will fail the same way every time. Those surface as ApiError to the engine.
"""
import random
import time

import httpx

RETRY_STATUS = {429, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status, message, attempts=1):
        super().__init__(f"{status}: {message}")
        self.status, self.message, self.attempts = status, message, attempts


class CrmClient:
    def __init__(self, http: httpx.Client, max_attempts=5, base_delay=0.5, sleep=time.sleep, rng=None, on_event=None):
        self.http, self.max_attempts, self.base_delay = http, max_attempts, base_delay
        self.sleep, self.rng = sleep, rng or random.Random(0)
        self.on_event = on_event or (lambda kind, detail: None)
        self.stats = {"calls": 0, "retries": 0, "rate_limited": 0, "server_errors": 0, "network_errors": 0}

    def _request(self, method, url, **kw):
        last = None
        for attempt in range(1, self.max_attempts + 1):
            self.stats["calls"] += 1
            try:
                resp = self.http.request(method, url, **kw)
            except httpx.TransportError as exc:
                self.stats["network_errors"] += 1
                last = ApiError(0, f"network error: {exc.__class__.__name__}", attempt)
                delay = self._delay(attempt, None)
            else:
                if resp.status_code not in RETRY_STATUS:
                    if resp.status_code >= 400:
                        try:
                            msg = resp.json().get("message", resp.text)
                        except Exception:
                            msg = resp.text
                        raise ApiError(resp.status_code, msg, attempt)
                    return resp
                self.stats["rate_limited" if resp.status_code == 429 else "server_errors"] += 1
                last = ApiError(resp.status_code, "retries exhausted", attempt)
                delay = self._delay(attempt, resp.headers.get("Retry-After"))
            if attempt < self.max_attempts:
                self.stats["retries"] += 1
                self.on_event("retry", {"method": method, "url": url, "attempt": attempt, "status": last.status, "wait_s": round(delay, 2)})
                self.sleep(delay)
        raise last

    def _delay(self, attempt, retry_after):
        if retry_after and retry_after.replace(".", "", 1).isdigit():
            return float(retry_after) + self.rng.uniform(0, 0.1)
        return self.base_delay * (2 ** (attempt - 1)) * self.rng.uniform(0.8, 1.2)

    # -- objects --
    def create(self, otype, props):
        return self._request("POST", f"/crm/v3/objects/{otype}", json={"properties": props}).json()

    def update(self, otype, oid, props):
        return self._request("PATCH", f"/crm/v3/objects/{otype}/{oid}", json={"properties": props}).json()

    def delete(self, otype, oid):
        self._request("DELETE", f"/crm/v3/objects/{otype}/{oid}")

    def get(self, otype, oid):
        return self._request("GET", f"/crm/v3/objects/{otype}/{oid}").json()

    def find(self, otype, prop, value):
        data = self._request("POST", f"/crm/v3/objects/{otype}/search", json={"property": prop, "value": value}).json()
        return data["results"]

    def associate(self, contact_id, company_id):
        self._request("PUT", f"/crm/v3/objects/contacts/{contact_id}/associations/companies/{company_id}")
