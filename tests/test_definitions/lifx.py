# LIFX device tests using lifx-emulator-core
# The emulator runs a Ceiling matrix device (8x8 = 64 pixels) on 127.0.0.1, at
# an OS-assigned port that the device config passes as "port"
# LIFX devices auto-detect type on connect and update config accordingly
#
# These tests run last because the LIFX emulator is bound to 127.0.0.1
# and no coexistence rule exists between LIFX and the DDP test jig.
# The test groups before this one have deleted the test jig, which has the
# same IP.
#
# 1. Create a LIFX device
# 2. Check the LIFX device exists
# 3. Delete the LIFX device
# 4. Test find_lifx endpoint validation (missing ip_address)
from tests import conftest
from tests.test_utilities.test_utils import APITestCase, SystemInfo

_available_fps = SystemInfo.calc_available_fps()
_default_lifx_fps = next(
    (f for f in _available_fps if f >= 30), list(_available_fps)[-1]
)

lifx_tests = {
    "create_lifx_device": APITestCase(
        execution_order=1,
        method="POST",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={
            "type": "lifx",
            "config": {
                "icon_name": "mdi:lightbulb",
                "center_offset": 0,
                "refresh_rate": _default_lifx_fps,
                "pixel_count": 1,
                "name": "CI LIFX Test",
                "ip_address": "127.0.0.1",
                "port": conftest.lifx_emulator_port,
            },
        },
        expected_response_keys=["status", "payload", "device"],
        expected_response_values=[
            {"status": "success"},
            {
                "device": {
                    "type": "lifx",
                    "config": {
                        "icon_name": "mdi:lightbulb",
                        "center_offset": 0,
                        "refresh_rate": _default_lifx_fps,
                        # Auto-detected from emulated matrix device
                        "pixel_count": 64,
                        "name": "CI LIFX Test",
                        "ip_address": "127.0.0.1",
                        "port": conftest.lifx_emulator_port,
                        "serial": "d073d9000001",
                        "lifx_class": "CeilingLight",
                        "lifx_type": "matrix",
                        "matrix_width": 8,
                        "matrix_height": 8,
                    },
                    "id": "<device CI LIFX Test>",
                    "virtuals": [],
                }
            },
        ],
    ),
    "check_lifx_device": APITestCase(
        execution_order=2,
        method="GET",
        api_endpoint="/api/devices",
        expected_return_code=200,
        expected_response_keys=["status", "devices"],
        expected_response_values=[
            {
                "status": "success",
                "devices": {
                    "<device CI LIFX Test>": {
                        "config": {
                            "icon_name": "mdi:lightbulb",
                            "center_offset": 0,
                            "refresh_rate": _default_lifx_fps,
                            "pixel_count": 64,
                            "name": "CI LIFX Test",
                            "ip_address": "127.0.0.1",
                            "port": conftest.lifx_emulator_port,
                            "serial": "d073d9000001",
                            "lifx_class": "CeilingLight",
                            "lifx_type": "matrix",
                            "matrix_width": 8,
                            "matrix_height": 8,
                        },
                        "id": "<device CI LIFX Test>",
                        "type": "lifx",
                        "online": True,
                        "virtuals": [],
                        "active_virtuals": [],
                        "own_virtual_id": "<virtual CI LIFX Test>",
                    },
                },
            }
        ],
    ),
    "delete_lifx_device": APITestCase(
        execution_order=3,
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual CI LIFX Test>",
        expected_return_code=200,
        expected_response_keys=["status"],
        expected_response_values=[{"status": "success"}],
        payload_to_send={"name": "CI LIFX Test"},
    ),
    # find_lifx endpoint validation tests
    # Send valid JSON without ip_address to test missing field validation
    # Note: Empty {} is falsy and becomes None in test framework, so use non-empty payload
    "find_lifx_missing_ip": APITestCase(
        execution_order=4,
        method="POST",
        api_endpoint="/api/find_lifx",
        expected_return_code=200,
        payload_to_send={"timeout": 1},
        expected_response_keys=["status"],
        expected_response_values=[{"status": "failed"}],
    ),
}
