# An effect that listens, so that LedFx has its audio input open while the
# audio_configs cases change the audio settings.
from tests.test_utilities.test_utils import APITestCase

effect_tests = {
    "set_energy_effect": APITestCase(
        execution_order=1,
        method="POST",
        api_endpoint="/api/virtuals/<virtual CI Test Jig>/effects",
        expected_return_code=200,
        payload_to_send={"type": "energy"},
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
        ],
    ),
    "check_energy_set": APITestCase(
        execution_order=2,
        method="GET",
        api_endpoint="/api/virtuals/<virtual CI Test Jig>/effects",
        expected_return_code=200,
        expected_response_keys=["effect"],
        expected_response_values=[
            {"effect": {"name": "Energy", "type": "energy"}},
        ],
    ),
}
