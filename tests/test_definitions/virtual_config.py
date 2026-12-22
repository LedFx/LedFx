from tests.test_utilities.test_utils import APITestCase, SystemInfo

test_count = 1

virtual_config_tests = {
    "cleanup_ci-test-device": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual CI Test Jig>",
        expected_return_code=200,
        expected_response_keys=[],
        expected_response_values=[],
        payload_to_send={},
    ),
    "create_dummy_device": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={
            "type": "dummy",
            "config": {
                "icon_name": "mdi:led-strip",
                "center_offset": 0,
                "refresh_rate": SystemInfo.default_fps(),
                "pixel_count": 32,
                "name": "test dummy",
            },
        },
        expected_response_keys=["status", "payload", "device"],
        expected_response_values=[
            {"status": "success"},
            {
                "device": {
                    "type": "dummy",
                    "config": {
                        "icon_name": "mdi:led-strip",
                        "center_offset": 0,
                        "refresh_rate": SystemInfo.default_fps(),
                        "pixel_count": 32,
                        "name": "test dummy",
                    },
                    "id": "<device test dummy>",
                    "virtuals": [],
                }
            },
        ],
    ),
    "create_dummy_device_2": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={
            "type": "dummy",
            "config": {
                "icon_name": "mdi:led-strip",
                "center_offset": 0,
                "refresh_rate": SystemInfo.default_fps(),
                "pixel_count": 128,
                "name": "test dummy 2",
            },
        },
        expected_response_keys=["status", "payload", "device"],
        expected_response_values=[
            {"status": "success"},
            {
                "device": {
                    "type": "dummy",
                    "config": {
                        "icon_name": "mdi:led-strip",
                        "center_offset": 0,
                        "refresh_rate": SystemInfo.default_fps(),
                        "pixel_count": 128,
                        "name": "test dummy 2",
                    },
                    "id": "<device test dummy 2>",
                    "virtuals": [],
                }
            },
        ],
    ),
    "modify_dummy_device": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/devices/<device test dummy>",
        expected_return_code=200,
        payload_to_send={
            "type": "dummy",
            "config": {
                "icon_name": "mdi:led-strip",
                "center_offset": 0,
                "refresh_rate": SystemInfo.default_fps(),
                "pixel_count": 64,
                "name": "test dummy",
            },
        },
        expected_response_keys=["status"],
        expected_response_values=[{"status": "success"}],
    ),
    "check_devices": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["status", "devices"],
        expected_response_values=[
            {"status": "success"},
            {
                "devices": {
                    "<device test dummy>": {
                        "config": {
                            "icon_name": "mdi:led-strip",
                            "center_offset": 0,
                            "refresh_rate": SystemInfo.default_fps(),
                            "pixel_count": 64,
                            "name": "test dummy",
                        },
                        "id": "<device test dummy>",
                        "type": "dummy",
                        "online": True,
                        "virtuals": [],
                        "active_virtuals": [],
                        "own_virtual_id": "<virtual test dummy>",
                    },
                    "<device test dummy 2>": {
                        "config": {
                            "icon_name": "mdi:led-strip",
                            "center_offset": 0,
                            "refresh_rate": SystemInfo.default_fps(),
                            "pixel_count": 128,
                            "name": "test dummy 2",
                        },
                        "id": "<device test dummy 2>",
                        "type": "dummy",
                        "online": True,
                        "virtuals": [],
                        "active_virtuals": [],
                        "own_virtual_id": "<virtual test dummy 2>",
                    },
                }
            },
        ],
    ),
    "create_first_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals",
        expected_return_code=200,
        payload_to_send={
            "config": {
                "mapping": "span",
                "grouping": 1,
                "icon_name": "mdi:led-strip-variant",
                "max_brightness": 1,
                "center_offset": 0,
                "preview_only": False,
                "transition_time": 0.4,
                "transition_mode": "Add",
                "frequency_min": 20,
                "frequency_max": 15000,
                "rows": 1,
                "name": "first virt",
                "rotate": 0,
            }
        },
        expected_response_keys=["status", "payload", "virtual"],
        expected_response_values=[
            {"status": "success"},
            {
                "virtual": {
                    "config": {
                        "mapping": "span",
                        "grouping": 1,
                        "icon_name": "mdi:led-strip-variant",
                        "max_brightness": 1.0,
                        "center_offset": 0,
                        "preview_only": False,
                        "transition_time": 0.4,
                        "transition_mode": "Add",
                        "frequency_min": 20,
                        "frequency_max": 15000,
                        "rows": 1,
                        "name": "first virt",
                        "rotate": 0,
                        "complex_segments": False,
                    },
                    "id": "<virtual first virt>",
                    "is_device": False,
                    "auto_generated": False,
                }
            },
        ],
    ),
    "modify_first_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals",
        expected_return_code=200,
        payload_to_send={
            "id": "<virtual first virt>",
            "config": {
                "mapping": "span",
                "grouping": 1,
                "icon_name": "mdi:led-strip-variant",
                "max_brightness": 1,
                "center_offset": 0,
                "preview_only": False,
                "transition_time": 0.4,
                "transition_mode": "Add",
                "frequency_min": 20,
                "frequency_max": 15000,
                "rows": 8,
                "name": "first virt",
                "rotate": 0,
            },
        },
        expected_response_keys=["status", "payload", "virtual"],
        expected_response_values=[
            {"status": "success"},
            {
                "virtual": {
                    "config": {
                        "mapping": "span",
                        "grouping": 1,
                        "icon_name": "mdi:led-strip-variant",
                        "max_brightness": 1.0,
                        "center_offset": 0,
                        "preview_only": False,
                        "transition_time": 0.4,
                        "transition_mode": "Add",
                        "frequency_min": 20,
                        "frequency_max": 15000,
                        "rows": 8,
                        "name": "first virt",
                        "rotate": 0,
                        "complex_segments": False,
                    },
                    "id": "<virtual first virt>",
                    "is_device": False,
                    "auto_generated": False,
                }
            },
        ],
    ),
    "add_first_segment": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual first virt>",
        expected_return_code=200,
        payload_to_send={"segments": [["<device test dummy>", 0, 60, False]]},
        expected_response_keys=["status"],
        expected_response_values=[
            {"status": "success", "segments": [["<device test dummy>", 0, 60, False]]}
        ],
    ),
    "add_second_segment": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual first virt>",
        expected_return_code=200,
        payload_to_send={
            "segments": [
                ["<device test dummy>", 0, 63, False],
                ["<device test dummy 2>", 70, 127, False],
            ]
        },
        expected_response_keys=["status"],
        expected_response_values=[
            {
                "status": "success",
                "segments": [
                    ["<device test dummy>", 0, 63, False],
                    ["<device test dummy 2>", 70, 127, False],
                ],
            }
        ],
    ),
    "delete_dummy_device": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy>",
        expected_return_code=200,
        expected_response_keys=[],
        expected_response_values=[],
        payload_to_send={},
    ),
    "check_segments_after_device_delete": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals",
        expected_return_code=200,
        expected_response_keys=["status", "virtuals"],
        expected_response_values=[
            {"status": "success"},
            {
                "virtuals": {
                    "<virtual test dummy 2>": {
                        "config": {
                            "name": "test dummy 2",
                            "icon_name": "mdi:led-strip",
                            "rows": 1,
                            "frequency_max": 15000,
                            "center_offset": 0,
                            "transition_time": 0.4,
                            "frequency_min": 20,
                            "transition_mode": "Add",
                            "max_brightness": 1.0,
                            "preview_only": False,
                            "mapping": "span",
                            "grouping": 1,
                            "rotate": 0,
                            "complex_segments": False,
                        },
                        "id": "<virtual test dummy 2>",
                        "is_device": "<device test dummy 2>",
                        "part_of": None,
                        "auto_generated": False,
                        "segments": [["<device test dummy 2>", 0, 127, False]],
                        "pixel_count": 128,
                        "active": False,
                        "streaming": False,
                        "last_effect": None,
                        "dmx_mapped": False,
                        "dmx_paused": False,
                        "effect": {},
                    },
                    "<virtual first virt>": {
                        "config": {
                            "mapping": "span",
                            "grouping": 1,
                            "icon_name": "mdi:led-strip-variant",
                            "max_brightness": 1.0,
                            "center_offset": 0,
                            "preview_only": False,
                            "transition_time": 0.4,
                            "transition_mode": "Add",
                            "frequency_min": 20,
                            "frequency_max": 15000,
                            "rows": 8,
                            "name": "first virt",
                            "rotate": 0,
                            "complex_segments": False,
                        },
                        "id": "<virtual first virt>",
                        "is_device": False,
                        "part_of": None,
                        "auto_generated": False,
                        "segments": [["<device test dummy 2>", 70, 127, False]],
                        "pixel_count": 58,
                        "active": False,
                        "streaming": False,
                        "last_effect": None,
                        "dmx_mapped": False,
                        "dmx_paused": False,
                        "effect": {},
                    },
                }
            },
        ],
    ),
    "set_effect_to_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={"type": "rainbow"},
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
            # lets just check status, not details
        ],
    ),
    "modify_effect_to_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={
            "type": "rainbow",
            "config": {"flip": True, "mirror": True, "speed": 3.0},
        },
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
            # success is enough, lets not check details
        ],
    ),
    "delete_effect_from_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["status", "effect"],
        expected_response_values=[{"status": "success"}, {"effect": {}}],
        # no sleep: tests DummyEffect protection while the transition plays out
    ),
    # need to run this test before delete from effects, or will fail.
    "set_effect_to_last_active": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals/<virtual test dummy 2>",
        expected_return_code=200,
        payload_to_send={"active": True},
        expected_response_keys=["status", "active"],
        expected_response_values=[{"status": "success"}, {"active": True}],
    ),
    "check_effect_is_last_effect": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["effect"],
        expected_response_values=[
            # we want to be sure we got the right fallback effect
            # so we need to check the details and these will need
            # servicing if base effect configurations change such
            # as the addition of diag key
            {
                "effect": {
                    "config": {
                        "background_brightness": 1.0,
                        "background_color": "#000000",
                        "blur": 0.0,
                        "brightness": 1.0,
                        "flip": True,
                        "frequency": 1.0,
                        "mirror": True,
                        "speed": 3.0,
                        "diag": False,
                    },
                    "name": "Rainbow",
                    "type": "rainbow",
                }
            }
        ],
    ),
    "delete_effect_from_virtual_again": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["status", "effect"],
        expected_response_values=[{"status": "success"}, {"effect": {}}],
        # Waits out the transition clock, so the next case reactivates a
        # virtual whose transition to off has completed
        sleep_after_test=1.0,
    ),
    # need to run this test before delete from effects, or will fail.
    "set_effect_to_last_active_again": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals/<virtual test dummy 2>",
        expected_return_code=200,
        payload_to_send={"active": True},
        expected_response_keys=["status", "active"],
        expected_response_values=[{"status": "success"}, {"active": True}],
    ),
    "check_effect_is_last_effect_again": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["effect"],
        expected_response_values=[
            # we want to be sure we got the right fallback effect
            # so we need to check the details and these will need
            # servicing if base effect configurations change such
            # as the addition of diag key
            {
                "effect": {
                    "config": {
                        "background_brightness": 1.0,
                        "background_color": "#000000",
                        "blur": 0.0,
                        "brightness": 1.0,
                        "flip": True,
                        "frequency": 1.0,
                        "mirror": True,
                        "speed": 3.0,
                        "diag": False,
                    },
                    "name": "Rainbow",
                    "type": "rainbow",
                }
            }
        ],
    ),
    "delete_effect_from_effects_from_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects/delete",
        expected_return_code=200,
        payload_to_send={"type": "rainbow"},
        expected_response_keys=["status"],
        expected_response_values=[
            {"status": "success"},
        ],
    ),
    "set_preset_effect_to_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/presets",
        expected_return_code=200,
        payload_to_send={
            "category": "ledfx_presets",
            "effect_id": "rainbow",
            "preset_id": "cascade",
        },
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
            # lets just check status, not details
        ],
    ),
    "set_user_preset_to_current": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/presets",
        expected_return_code=200,
        payload_to_send={"name": "cheap-trick"},
        expected_response_keys=["status", "preset"],
        expected_response_values=[
            {"status": "success"},
            # lets just check status, not details
        ],
    ),
    "set_user_preset_effect_to_virtual": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/presets",
        expected_return_code=200,
        payload_to_send={
            "category": "user_presets",
            "effect_id": "rainbow",
            "preset_id": "<preset cheap-trick>",
        },
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
            # lets just check status, not details
        ],
    ),
    "create_dummy_device_again": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={
            "type": "dummy",
            "config": {
                "icon_name": "mdi:led-strip",
                "center_offset": 0,
                "refresh_rate": SystemInfo.default_fps(),
                "pixel_count": 32,
                "name": "test dummy",
            },
        },
        expected_response_keys=["status", "payload", "device"],
        expected_response_values=[
            {"status": "success"},
            {
                "device": {
                    "type": "dummy",
                    "config": {
                        "icon_name": "mdi:led-strip",
                        "center_offset": 0,
                        "refresh_rate": SystemInfo.default_fps(),
                        "pixel_count": 32,
                        "name": "test dummy",
                    },
                    "id": "<device test dummy>",
                    "virtuals": [],
                }
            },
        ],
    ),
    "create_dummy_device_3": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/devices",
        expected_return_code=200,
        payload_to_send={
            "type": "dummy",
            "config": {
                "icon_name": "mdi:led-strip",
                "center_offset": 0,
                "refresh_rate": SystemInfo.default_fps(),
                "pixel_count": 32,
                "name": "test dummy 3",
            },
        },
        expected_response_keys=["status", "payload", "device"],
        expected_response_values=[
            {"status": "success"},
            {
                "device": {
                    "type": "dummy",
                    "config": {
                        "icon_name": "mdi:led-strip",
                        "center_offset": 0,
                        "refresh_rate": SystemInfo.default_fps(),
                        "pixel_count": 32,
                        "name": "test dummy 3",
                    },
                    "id": "<device test dummy 3>",
                    "virtuals": [],
                }
            },
        ],
    ),
    "set_effect_to_virtual_again": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="POST",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={"type": "rainbow"},
        expected_response_keys=["status", "effect"],
        expected_response_values=[
            {"status": "success"},
            # lets just check status, not details
        ],
    ),
    "copy_effects_to_virtuals": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="PUT",
        api_endpoint="/api/virtuals_tools/<virtual test dummy 2>",
        expected_return_code=200,
        payload_to_send={
            "tool": "copy",
            "target": ["<virtual test dummy>", "<virtual test dummy 3>"],
        },
        expected_response_keys=["status", "tool"],
        expected_response_values=[
            {"status": "success"},
            {"tool": "copy"},
        ],
    ),
    "get_effect_for_dummy_1": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals/<virtual test dummy>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["effect"],
        expected_response_values=[
            # we want to be sure we got the right fallback effect
            # so we need to check the details and these will need
            # servicing if base effect configurations change such
            # as the addition of diag key
            {
                "effect": {
                    "config": {
                        "background_brightness": 1.0,
                        "background_color": "#000000",
                        "blur": 7.7,
                        "brightness": 1.0,
                        "flip": False,
                        "frequency": 0.32,
                        "mirror": True,
                        "speed": 0.3,
                        "diag": False,
                    },
                    "name": "Rainbow",
                    "type": "rainbow",
                }
            }
        ],
    ),
    "get_effect_for_dummy_2": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals/<virtual test dummy 2>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["effect"],
        expected_response_values=[
            # we want to be sure we got the right fallback effect
            # so we need to check the details and these will need
            # servicing if base effect configurations change such
            # as the addition of diag key
            {
                "effect": {
                    "config": {
                        "background_brightness": 1.0,
                        "background_color": "#000000",
                        "blur": 7.7,
                        "brightness": 1.0,
                        "flip": False,
                        "frequency": 0.32,
                        "mirror": True,
                        "speed": 0.3,
                        "diag": False,
                    },
                    "name": "Rainbow",
                    "type": "rainbow",
                }
            }
        ],
    ),
    "get_effect_for_dummy_3": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="GET",
        api_endpoint="/api/virtuals/<virtual test dummy 3>/effects",
        expected_return_code=200,
        payload_to_send={},
        expected_response_keys=["effect"],
        expected_response_values=[
            # we want to be sure we got the right fallback effect
            # so we need to check the details and these will need
            # servicing if base effect configurations change such
            # as the addition of diag key
            {
                "effect": {
                    "config": {
                        "background_brightness": 1.0,
                        "background_color": "#000000",
                        "blur": 7.7,
                        "brightness": 1.0,
                        "flip": False,
                        "frequency": 0.32,
                        "mirror": True,
                        "speed": 0.3,
                        "diag": False,
                    },
                    "name": "Rainbow",
                    "type": "rainbow",
                }
            }
        ],
    ),
    "cleanup_dummy_device": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy>",
        expected_return_code=200,
        expected_response_keys=[],
        expected_response_values=[],
        payload_to_send={},
    ),
    "cleanup_dummy_device_2": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy 2>",
        expected_return_code=200,
        expected_response_keys=[],
        expected_response_values=[],
        payload_to_send={},
    ),
    "cleanup_dummy_device_3": APITestCase(
        execution_order=(test_count := test_count + 1),
        method="DELETE",
        api_endpoint="/api/virtuals/<virtual test dummy 3>",
        expected_return_code=200,
        expected_response_keys=[],
        expected_response_values=[],
        payload_to_send={},
    ),
}
