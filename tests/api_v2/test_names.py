"""A name in a request to v2 gets the same answer whatever it is the name of."""

from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest

from tests.api_v2.test_no_silent_change import (  # noqa: F401 - v2_ledfx is a fixture
    BIRD,
    CORAL,
    DAWN,
    DAWN_VALUE,
    DESK,
    NOTHING,
    WAVE,
    v2_ledfx,
)
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem

LONGEST = "x" * 128


@dataclass(frozen=True)
class Named:
    """A request that names something: names is what, as in the key of a refusal."""

    names: str
    method: str
    path: str
    rest: Mapping[str, object] = field(default_factory=dict[str, object])
    in_config: bool = False

    @property
    def loc(self) -> list[str]:
        return ["body", "config", "name"] if self.in_config else ["body", "name"]

    async def send(self, client: Client, name: str) -> tuple[int, dict[str, object]]:
        named = {"config": {"name": name}} if self.in_config else {"name": name}
        resp = await client.request(
            self.method, f"/api/v2{self.path}", json={**self.rest, **named}
        )
        return resp.status, await resp.json()


SERVERS = [
    Named(
        "sendspin_server",
        "POST",
        "/sendspin-servers",
        {"server_url": "ws://bath.test:8927/"},
    ),
    Named("snapcast_server", "POST", "/snapcast-servers", {"host": "192.0.2.9"}),
]
NAMED = [
    Named("color", "POST", "/colors", {"value": "#010203"}),
    Named("color", "PATCH", f"/colors/{CORAL}"),
    Named("gradient", "POST", "/gradients", {"value": DAWN_VALUE}),
    Named("gradient", "PATCH", f"/gradients/{DAWN}"),
    Named("effect", "POST", "/effect-definitions", {"definition": NOTHING}),
    Named("effect", "PUT", f"/effect-definitions/{WAVE}", {"definition": NOTHING}),
    Named("effect", "POST", "/effect-drafts", {"definition": NOTHING}),
    Named("preset", "POST", "/effects/rainbow/presets", {"config": {"speed": 1.0}}),
    Named("preset", "PATCH", "/effects/rainbow/presets/slow"),
    Named("preset", "POST", f"{BIRD}/save-preset"),
    Named("scene", "POST", "/scenes"),
    Named("scene", "PATCH", "/scenes/scn_party00000"),
    Named("scene", "POST", "/scenes/scn_party00000/snapshot"),
    Named("playlist", "POST", "/playlists", {"every_scene": True}),
    Named("playlist", "PATCH", "/playlists/pls_n1ght00000"),
    Named("pad_set", "POST", "/pad-sets"),
    Named("pad_set", "PATCH", "/pad-sets/ven_stage00000"),
    Named("light", "POST", f"{BIRD}/duplicate"),
    Named("light", "POST", "/virtuals", in_config=True),
    Named("light", "PATCH", BIRD, in_config=True),
    Named("device", "POST", "/devices", {"type": "dummy"}, in_config=True),
    Named("device", "PATCH", f"/devices/{IDS.strip}", in_config=True),
    Named("integration", "POST", "/integrations", {"type": "spotify"}, in_config=True),
    Named("integration", "PATCH", DESK, in_config=True),
]


def _id(named: Named) -> str:
    return f"{named.method} {named.path}"


@pytest.mark.parametrize("sent", ["  Fresh one ", "Fresh one\r\n"])
@pytest.mark.parametrize("named", NAMED, ids=_id)
async def test_the_spaces_around_a_name_go(
    v2_client: Client, named: Named, sent: str
) -> None:
    status, answer = await named.send(v2_client, sent)
    assert status in (200, 201), answer
    shown = answer["config"] if named.in_config else answer
    assert isinstance(shown, dict)
    assert shown["name"] == "Fresh one"


@pytest.mark.parametrize(
    "name", ["", "  ", " " * 129, "\u200b", "\u3164 \ufeff", "\x00\ufe0f"]
)
@pytest.mark.parametrize("named", [*NAMED, *SERVERS], ids=_id)
async def test_a_blank_name_is_refused_in_a_sentence(
    v2_client: Client, named: Named, name: str
) -> None:
    before = core_of(v2_client).config.model_dump()
    status, problem = await named.send(v2_client, name)
    assert status == 422
    assert str(problem["detail"]).endswith(" needs a name"), problem
    assert problem["errors"] == [
        {
            "loc": named.loc,
            "msg": problem["detail"],
            "type": f"{named.names}_name_missing",
            "params": {},
        }
    ]
    assert core_of(v2_client).config.model_dump() == before


@pytest.mark.parametrize("named", [*NAMED, *SERVERS], ids=_id)
async def test_a_name_has_128_characters_at_most(
    v2_client: Client, named: Named
) -> None:
    status, problem = await named.send(v2_client, LONGEST + "x")
    assert status == 422
    errors = problem["errors"]
    assert isinstance(errors, list)
    assert (errors[0]["loc"], errors[0]["type"]) == (named.loc, "string_too_long")
    status, answer = await named.send(v2_client, f" {LONGEST} ")
    assert status in (200, 201), answer


@pytest.mark.parametrize(
    "name",
    ["two\nlines", "a\tb", "nul\x00", "\x7fdel", "c1\x85x", "a\u2028b", "a\u2029b"],
)
@pytest.mark.parametrize("named", [*NAMED, *SERVERS], ids=_id)
async def test_a_control_character_is_refused(
    v2_client: Client, named: Named, name: str
) -> None:
    status, problem = await named.send(v2_client, name)
    assert status == 422
    assert problem["errors"] == [
        {
            "loc": named.loc,
            "msg": "A name can't have a line break, a tab or another control character",
            "type": "name_has_control_character",
            "params": {},
        }
    ]


@pytest.mark.parametrize("name", ["👩\u200d🚀", "می\u200cخواهم", "❤\ufe0f", "寝室"])
async def test_an_invisible_character_inside_a_name_stays(
    v2_client: Client, name: str
) -> None:
    status, answer = await NAMED[0].send(v2_client, name)
    assert (status, answer["name"]) == (201, name)


@pytest.mark.parametrize(
    ("path", "change"),
    [
        ("/scenes/scn_party00000", {"tags": "loud"}),
        ("/playlists/pls_n1ght00000", {"mode": "shuffle"}),
        ("/pad-sets/ven_stage00000", {"dmx_paused": True}),
        ("/effects/rainbow/presets/slow", {"config": {"speed": 1.0}}),
        (f"/colors/{CORAL}", {"value": "#010203"}),
        (BIRD, {"config": {"max_brightness": 0.5}}),
    ],
)
@pytest.mark.parametrize("stored", [" Old ", "  ", "a\nb", "\u200b", "x" * 200])
async def test_a_stored_name_stays_when_something_else_changes(
    v2_client: Client, path: str, change: dict[str, object], stored: str
) -> None:
    """v1 stores a name as it is sent, and one of spaces from an old config stays."""
    core = core_of(v2_client)
    config = core.config
    config.scenes["scn_party00000"].name = stored
    config.playlists["pls_n1ght00000"].name = stored
    core.playlists._playlists["pls_n1ght00000"]["name"] = stored
    config.venues["ven_stage00000"].name = stored
    config.user_presets["rainbow"]["slow"].name = stored
    config.user_colors[CORAL].name = stored
    bird = core.virtuals.get_or_raise(IDS.bird)
    bird._config = bird.config.model_copy(update={"name": stored})

    resp = await v2_client.patch(f"/api/v2{path}", json=change)
    assert resp.status == 200, await resp.text()
    assert (await resp.json())["name"] == stored


async def test_a_draft_that_is_changed_or_saved_has_the_same_rule(
    v2_client: Client,
) -> None:
    resp = await v2_client.post(
        "/api/v2/effect-drafts", json={"definition": NOTHING, "name": "Glow"}
    )
    path = f"/effect-drafts/{(await resp.json())['id']}"
    for named in (
        Named("effect", "PUT", path),
        Named("effect", "POST", f"{path}/save"),
    ):
        for refused in ("", "  ", "\u200b", "a\tb"):
            status, _ = await named.send(v2_client, refused)
            assert status == 422
        resp = await v2_client.get(f"/api/v2{path}")
        assert (await resp.json())["name"] == "Glow"
    _, changed = await Named("effect", "PUT", path).send(v2_client, " Shine ")
    assert changed["name"] == "Shine"
    _, saved = await Named("effect", "POST", f"{path}/save").send(v2_client, " Beam ")
    assert saved["name"] == "Beam"


async def test_a_blank_stored_name_can_be_sent_back(v2_client: Client) -> None:
    core_of(v2_client).config.scenes["scn_party00000"].name = "  "
    resp = await v2_client.patch("/api/v2/scenes/scn_party00000", json={"name": "  "})
    assert resp.status == 200, await resp.text()


async def test_a_saved_effect_without_a_name_can_be_changed(v2_client: Client) -> None:
    core_of(v2_client).config.effect_definitions[WAVE].name = ""
    body = {"name": "", "definition": NOTHING}
    resp = await v2_client.put(f"/api/v2/effect-definitions/{WAVE}", json=body)
    assert resp.status == 200, await resp.text()


@pytest.mark.parametrize("server", SERVERS, ids=_id)
async def test_a_refused_server_name_is_the_one_that_was_typed(
    v2_client: Client, server: Named
) -> None:
    kind = "Sendspin" if "sendspin" in server.path else "Snapcast"
    status, answer = await server.send(v2_client, "寝室")
    assert (status, answer["id"]) == (201, "default")
    status, problem = await server.send(v2_client, "台所")
    assert status == 409
    assert problem["detail"] == (
        f'"台所" gives the id "default", which another {kind} server has'
    )


async def test_both_kinds_of_servers_know_ledfx_by_a_name(v2_client: Client) -> None:
    for kind in ("sendspin", "snapcast"):
        url = f"/api/v2/{kind}-servers/kitchen"
        resp = await v2_client.patch(url, json={"client_name": " Lights "})
        assert (await resp.json())["client_name"] == "Lights"
        resp = await v2_client.patch(url, json={"client_name": "  "})
        await expect_problem(resp, 422, "validation")


async def test_a_mapping_needs_no_name(v2_client: Client) -> None:
    url = "/api/v2/integrations/int_m1xer00000/mappings/dmx_0000000001"
    for sent, shown in ((" Wash ", "Wash"), ("  ", None), ("Wash", "Wash"), ("", None)):
        resp = await v2_client.patch(url, json={"name": sent})
        assert resp.status == 200, await resp.text()
        assert (await resp.json())["name"] == shown
    resp = await v2_client.patch(url, json={"name": "a\nb"})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["errors"][0]["loc"] == ["body", "name"]


async def test_a_server_gets_its_id_from_its_name(v2_client: Client) -> None:
    for server in SERVERS:
        status, answer = await server.send(v2_client, " Bath Room ")
        assert (status, answer["id"]) == (201, "bath-room")
        status, _ = await server.send(v2_client, "bath room")
        assert status == 409


async def test_pads_without_a_name_are_told_so(v2_client: Client) -> None:
    resp = await v2_client.post("/api/v2/pad-sets", json={"name": " "})
    problem = await expect_problem(resp, 422, "validation")
    assert problem["detail"] == "A set of pads needs a name"
