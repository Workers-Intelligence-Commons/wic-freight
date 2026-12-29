"""The calls the freight command makes of the service FREIGHT names, with
the token FREIGHT_TOKEN holds.

The service is asked its version before anything else (freight.versions).

    Freight()                      the service the settings name; WrongVersion for one this command was not made for
        call(method, path, ...)    the JSON of its answer; Problem for a refusal, Unavailable without an answer
        pages(path, name)          every entry of the pages of a route, under that name
"""

import json
from collections.abc import Iterator

import httpx2

from freight.remote import Problem, Unavailable
from freight.settings import address, setting
from freight.versions import HEADER, VERSION, check

TIMEOUT = httpx2.Timeout(connect=10, read=300, write=120, pool=None)  # a check of erasures may read every read log


class Freight:
    def __init__(self):
        token = setting("FREIGHT_TOKEN")
        self._http = httpx2.Client(base_url=address("FREIGHT"), timeout=TIMEOUT,
                                   headers={"Authorization": f"Bearer {token}"} if token else {})
        self._known = False  # whether it said a version that suits

    def call(self, method: str, path: str, body=None, **query):
        if not self._known:
            check("freight", self._answer("GET", "/v1/health").headers.get(HEADER), VERSION)
            self._known = True
        answer = self._answer(method, path, json=body, params=query)
        try:
            found = answer.json()
            if answer.is_success:
                return found
            raise Problem(f"{found['code']}: {found['detail']}", found["code"], answer.status_code)
        except (ValueError, KeyError, TypeError):
            raise Problem(f"what answers at {self._http.base_url} is no freight (status {answer.status_code})", None,
                          answer.status_code) from None

    def _answer(self, method: str, path: str, **sent) -> httpx2.Response:
        try:
            return self._http.request(method, path, **sent)
        except httpx2.TransportError as error:
            raise Unavailable(f"the freight at {self._http.base_url} does not answer: {error}") from None

    def pages(self, path: str, name: str) -> Iterator[dict]:
        after = {}
        while True:
            page = self.call("GET", path, **after)
            yield from page[name]
            if page["after"] is None:
                return
            after = {"after": page["after"]}
