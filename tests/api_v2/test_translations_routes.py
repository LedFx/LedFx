"""LedFx's texts in another language: GET /translations, and ?language= of the
routes that answer with texts of settings."""

import json
import threading
from collections.abc import Mapping
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from typing_extensions import override

import ledfx.translations
from ledfx.api.v2.core import binding
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.routes import effects, schemas, translations
from ledfx.translations import ENGLISH, TRANSLATIONS, Translations

Client = TestClient[web.Request, web.Application]

FOLDER = Path(ledfx.translations.__file__).parent
FORMS = {"one": "Ein Bild", "few": "{most} Bilder", "other": "{most} Bilder!"}
GERMAN = {
    "language_name": "Deutsch",
    "light_not_found": "Kein Licht '{id}'",
    "color_name_red": "Rot",
    "schemas_speed_title": "Tempo",
    "schemas_category_non_reactive": "Ohne Musik",
    "schemas_effect_rainbow_summary": "Alle Farben",
    "schemas_node_noise_help": "Wolken",
    "schemas_recipe_bass_wave_help": "Eine Welle",
    "too_many_pictures": [
        {
            "declarations": ["input most", "local form = most: plural"],
            "selectors": ["form"],
            "match": {f"form={form}": text for form, text in FORMS.items()},
        }
    ],
}


@pytest.fixture
def german(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Translations:
    """LedFx with a few texts in German."""
    english = json.dumps(dict(TRANSLATIONS.texts(ENGLISH)))
    (tmp_path / "en.json").write_text(english, "utf-8")
    (tmp_path / "de.json").write_text(json.dumps(GERMAN), "utf-8")
    ours = Translations(tmp_path)
    for module in (binding, effects, schemas, translations):
        monkeypatch.setattr(module, "TRANSLATIONS", ours)
    return ours


@pytest.mark.usefixtures("german")
async def test_the_languages_are_listed_by_their_own_names(v2_client: Client) -> None:
    resp = await v2_client.get("/api/v2/translations")
    assert await resp.json() == [
        {"language": "en", "name": "English"},
        {"language": "de", "name": "Deutsch"},
    ]


@pytest.mark.usefixtures("german")
@pytest.mark.parametrize("wanted", ["de", "de-AT", "DE"])
async def test_a_client_gets_the_sentences_it_looks_up(
    v2_client: Client, wanted: str
) -> None:
    resp = await v2_client.get(f"/api/v2/translations/{wanted}")
    assert resp.headers["Content-Language"] == "de"
    assert await resp.json() == {
        "language": "de",
        "messages": {
            "language_name": "Deutsch",
            "light_not_found": "Kein Licht '{id}'",
            "color_name_red": "Rot",
            "too_many_pictures": {"value": "most", "forms": FORMS},
        },
    }


async def test_english_has_every_sentence(v2_client: Client) -> None:
    """Those of pydantic too. The values are still to be filled in."""
    answer = await (await v2_client.get("/api/v2/translations/en")).json()
    assert "{id}" in answer["messages"]["light_not_found"]
    assert "missing" in answer["messages"]


async def test_a_language_that_ledfx_does_not_have_is_a_404(v2_client: Client) -> None:
    resp = await v2_client.get("/api/v2/translations/xx")
    assert resp.status == 404
    assert (await resp.json())["message"] == {
        "key": "language_not_found",
        "params": {"id": "xx"},
    }


@pytest.mark.parametrize("wanted", ["d", "..", "de_AT", "de-", "a" * 9])
async def test_what_is_no_language_tag_is_refused(
    v2_client: Client, wanted: str
) -> None:
    resp = await v2_client.get("/api/v2/schemas", params={"language": wanted})
    assert resp.status == 422


def _title_of_speed(schema: Mapping[str, Mapping[str, Mapping[str, object]]]) -> object:
    speed = schema["schema"]["properties"]["speed"]
    assert isinstance(speed, dict)
    return speed["title"]


@pytest.mark.usefixtures("german")
async def test_the_settings_are_in_the_language_asked_for(v2_client: Client) -> None:
    resp = await v2_client.get(
        "/api/v2/schemas/effect/rainbow", params={"language": "de-AT"}
    )
    rainbow = await resp.json()
    english = await (await v2_client.get("/api/v2/schemas/effect/rainbow")).json()
    assert resp.headers["Content-Language"] == "de"
    assert _title_of_speed(rainbow) == "Tempo"
    assert rainbow["summary"] == "Alle Farben"
    # What has no German text stays as it is.
    assert (rainbow["name"], rainbow["category"]) == (
        english["name"],
        english["category"],
    )
    assert rainbow["category_name"] == "Ohne Musik"
    for path in ("/api/v2/schemas", "/api/v2/schemas/effect"):
        listed = await (await v2_client.get(path, params={"language": "de"})).json()
        assert rainbow in listed


@pytest.mark.usefixtures("german")
@pytest.mark.parametrize("wanted", [{}, {"language": "en-GB"}, {"language": "xx"}])
async def test_otherwise_the_settings_are_in_english(
    v2_client: Client, wanted: dict[str, str]
) -> None:
    resp = await v2_client.get("/api/v2/schemas/effect/rainbow", params=wanted)
    assert resp.headers["Content-Language"] == "en"
    assert _title_of_speed(await resp.json()) != "Tempo"


@pytest.mark.usefixtures("german")
async def test_each_language_has_its_etag(v2_client: Client) -> None:
    path = "/api/v2/schemas/effect/rainbow"
    german = await v2_client.get(path, params={"language": "de"})
    known = {"If-None-Match": german.headers["ETag"]}
    again = await v2_client.get(path, params={"language": "de"}, headers=known)
    assert again.status == 304
    assert again.headers["Content-Language"] == "de"
    english = await v2_client.get(path, headers=known)
    assert english.status == 200


@pytest.mark.usefixtures("german")
async def test_the_parts_of_an_effect_are_in_the_language_asked_for(
    v2_client: Client,
) -> None:
    german = {"language": "de"}
    resp = await v2_client.get("/api/v2/effect-node-types", params=german)
    assert resp.headers["Content-Language"] == "de"
    nodes = {node["type"]: node for node in (await resp.json())["nodes"]}
    assert nodes["noise"]["help"] == "Wolken"
    resp = await v2_client.get("/api/v2/effect-recipes", params=german)
    recipes = {recipe["id"]: recipe for recipe in await resp.json()}
    assert recipes["bass-wave"]["help"] == "Eine Welle"
    in_english = await (await v2_client.get("/api/v2/effect-recipes")).json()
    [english] = [recipe for recipe in in_english if recipe["id"] == "bass-wave"]
    assert recipes["bass-wave"]["name"] == english["name"]


async def test_a_localised_route_needs_a_language() -> None:
    router = Router(tag="t")

    @router.get("/a", localised=True)
    async def get_a() -> int:
        return 1

    with pytest.raises(binding.BuildError):
        binding.bind(router.routes[0])


async def test_the_contract_names_the_header(v2_client: Client) -> None:
    document = await (await v2_client.get("/api/v2/openapi.json")).json()
    localised = {
        path
        for path, item in document["paths"].items()
        if "Content-Language"
        in item.get("get", {}).get("responses", {}).get("200", {}).get("headers", {})
    }
    assert localised == {
        "/api/v2/effect-node-types",
        "/api/v2/effect-recipes",
        "/api/v2/schemas",
        "/api/v2/schemas/{kind}",
        "/api/v2/schemas/{kind}/{type}",
        "/api/v2/translations/{language}",
    }


async def test_the_longest_tag_is_taken(v2_client: Client) -> None:
    longest = "de-" + "-".join(["a" * 7] * 4)
    assert len(longest) == 35 - 1
    for wanted, status in ((longest + "a", 200), (longest + "ab", 422)):
        resp = await v2_client.get("/api/v2/schemas/hub", params={"language": wanted})
        assert resp.status == status, wanted


@pytest.mark.parametrize(
    "path", ["schemas/hub", "translations/en", "effect-node-types"]
)
async def test_the_loop_does_not_wait_for_the_files(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    readers: set[int] = set()

    class Noted(Translations):
        @override
        def nearest(self, wanted: str) -> str | None:
            readers.add(threading.get_ident())
            return super().nearest(wanted)

    ours = Noted(FOLDER)
    for module in (effects, schemas, translations):
        monkeypatch.setattr(module, "TRANSLATIONS", ours)
    assert (await v2_client.get(f"/api/v2/{path}")).status == 200
    assert readers
    assert threading.get_ident() not in readers
