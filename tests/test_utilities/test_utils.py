import json
import os
import re
import tempfile
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ledfx.utils import AVAILABLE_FPS

# Config dir of the live LedFx; its ledfx.log and ledfx-stdout.log land here.
# CI sets LEDFX_TEST_CONFIG_DIR so it can upload them; each worker of
# pytest-xdist has a LedFx of its own, so a folder of its own in there.
# Otherwise each pytest process gets its own dir, so a second run can't delete
# the first one's config.
# Named, not created, here: pytest imports this module twice (it matches test_*.py).
_ci_dir = os.environ.get("LEDFX_TEST_CONFIG_DIR")
TEST_CONFIG_DIR = (
    os.path.join(_ci_dir, os.environ.get("PYTEST_XDIST_WORKER", ""))
    if _ci_dir
    else os.path.join(tempfile.gettempdir(), f"ledfx-test-{os.getpid()}")
)


@dataclass
class APITestCase:
    """
    Represents a test case for the test runner.

    LedFx chooses the ids, so a case can't name one. Where it needs the id of
    what an earlier case made, it has "<device NAME>", "<virtual NAME>" or
    "<preset NAME>": see IdsByName.

    Attributes:
        execution_order (int): The order in which the test case should be executed. This order is within the test type/grouping, not the overall order of the tests.
        method (str): The HTTP method to be used for the API request.
        api_endpoint (str): The endpoint of the API to be tested, including the leading slash.
        expected_return_code (int): The expected return code of the API response.
        payload_to_send (Dict[str, Any], optional): The payload to be sent with the API request.
        expected_response_keys (List[str], optional): The expected keys in the API response payload. You don't need to specify the entire payload, just the keys you want to check.
        expected_response_values (List[Dict[str, Any]], optional): The expected values in the API response payload. You don't need to specify the entire payload, just the key:values you want to check.
        sleep_after_test (float, optional): The number of seconds to sleep after the test is complete. Defaults to 0.0. This is useful for tests that require a delay before the next test can be run.
    """

    execution_order: int
    method: Literal["GET", "POST", "PUT", "DELETE"]
    api_endpoint: str
    expected_return_code: int
    payload_to_send: dict[str, object] | None = None
    expected_response_keys: list[str] | None = None
    expected_response_values: list[dict[str, object]] | None = None
    sleep_after_test: float = 0


class IdsByName:
    """The ids of the devices, virtuals and user presets that a running LedFx
    has now, to put in the place of "<device NAME>" and so on."""

    def __init__(self, server: str) -> None:
        config = requests.get(f"http://{server}/api/config", timeout=10).json()
        self._ids: dict[str, str] = {}
        for device in config["devices"]:
            self._ids[f"<device {device['config']['name']}>"] = device["id"]
        for virtual in config["virtuals"]:
            self._ids[f"<virtual {virtual['config']['name']}>"] = virtual["id"]
        for presets in config["user_presets"].values():
            for preset_id, preset in presets.items():
                self._ids[f"<preset {preset['name']}>"] = preset_id

    def in_text(self, text: str) -> str:
        return re.sub("<[a-z]+ [^>]+>", self._id_of, text)

    def in_json(self, values: dict[str, object]) -> dict[str, object]:
        """A copy of values, with the ids in their places at any depth."""
        with_ids: dict[str, object] = json.loads(self.in_text(json.dumps(values)))
        return with_ids

    def _id_of(self, place: re.Match[str]) -> str:
        return self._ids[place.group()]


def delete_virtuals(server: str, names: Collection[str]) -> None:
    """Delete the virtuals with these names, and the devices whose own ones
    they are. A name that no virtual has is fine."""
    url = f"http://{server}/api/virtuals"
    virtuals = requests.get(url, timeout=10).json()["virtuals"]
    for virtual_id, virtual in virtuals.items():
        if virtual["config"]["name"] in names:
            requests.delete(f"{url}/{virtual_id}", timeout=10)


class HTTPSession:
    def __init__(
        self,
        retries=5,
        backoff_factor=0.25,
        status_forcelist=(500, 502, 504),
        allowed_methods=frozenset(
            ["HEAD", "TRACE", "GET", "PUT", "POST", "OPTIONS", "DELETE"]
        ),
    ):
        """
        Initialize the RetrySession object.

        Args:
            retries (int): The maximum number of retries for a request. Default is 5.
            backoff_factor (float): The backoff factor between retries. Default is 0.25.
            status_forcelist (tuple): The HTTP status codes that trigger a retry. Default is (500, 502, 504).
            allowed_methods (frozenset): The set of allowed HTTP methods. Default is {"HEAD", "TRACE", "GET", "PUT", "POST", "OPTIONS", "DELETE"}.
        """
        self.retries = retries
        self.backoff_factor = backoff_factor
        self.status_forcelist = status_forcelist
        self.allowed_methods = allowed_methods
        self.session = self.requests_retry_session()

    def requests_retry_session(self):
        """
        Creates a session object with retry functionality for making HTTP requests.

        Returns:
            requests.Session: A session object with retry functionality.
        """
        session = requests.Session()
        retry = Retry(
            total=None,
            read=self.retries,
            connect=self.retries,
            backoff_factor=self.backoff_factor,
            status_forcelist=self.status_forcelist,
            allowed_methods=self.allowed_methods,
            raise_on_status=False,
            other=self.retries,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def send_test_api_request(self, url, method, payload: str | dict | None = None):
        """
        Sends a test API request to the specified URL using the specified HTTP method.

        Args:
            url (str): The URL to send the request to.
            method (str): The HTTP method to use for the request (GET, POST, PUT, DELETE).
            payload (Optional[Union[str, dict]], optional): The payload to include in the request. Defaults to None.

        Returns:
            requests.Response: The response object containing the server's response to the request.

        Raises:
            ValueError: If an invalid HTTP method is provided.

        """
        headers = {"Content-Type": "application/json"}
        try:
            if method == "GET":
                response = self.session.get(url, headers=headers)
            elif method == "POST":
                response = self.session.post(url, json=payload, headers=headers)
            elif method == "PUT":
                response = self.session.put(url, json=payload, headers=headers)
            elif method == "DELETE":
                response = self.session.delete(url, json=payload, headers=headers)
            else:
                raise ValueError(f"Invalid method: {method}")
        except Exception as e:  # noqa: BLE001
            pytest.fail(f"An error occurred while sending the API request: {e!s}")
        return response


def default_refresh_rate(wanted: int = 60) -> int:
    """The refresh rate of a device for which nobody sets one: the lowest of this
    machine that is not under wanted."""
    return next((fps for fps in AVAILABLE_FPS if fps >= wanted), max(AVAILABLE_FPS))
