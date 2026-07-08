import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from addict import Dict
from django.utils.translation import activate

from geniza.corpus.iiif_utils import (
    AttrDictEncoder,
    GenizaIIIFPresentation,
    GenizaManifestImporter,
    convert_iiif_v3_collection,
    get_iiif_string,
    get_iiif_v3_string,
    is_iiif_v3,
)


def test_get_iiif_string():
    # plain string
    assert get_iiif_string("text") == "text"
    # language-labeled values
    language_vals = [
        {"@language": "de", "@value": "Universitätsbibliothek Heidelberg"},
        {"@language": "en", "@value": "Heidelberg University Library"},
    ]
    # make sure english is active language
    activate("en")
    assert get_iiif_string(language_vals) == "Heidelberg University Library"

    # try with an unavailable language, should fall back to English
    activate("he")
    assert get_iiif_string(language_vals) == "Heidelberg University Library"

    # no english available, should choose first option
    language_vals = [{"@language": "de", "@value": "Universitätsbibliothek Heidelberg"}]
    assert get_iiif_string(language_vals) == "Universitätsbibliothek Heidelberg"

    # list of strings, should return first string
    assert get_iiif_string(["text", "test"]) == "text"


def test_manifestimporter_canvas_id():
    jrl_canvas = Mock(
        id="https://example.co/servlet/iiif/m/ManchesterDev~95~2~25450~111734/canvas/c1"
    )

    gmi = GenizaManifestImporter()
    # new behavior
    assert (
        gmi.canvas_short_id(jrl_canvas) == "ManchesterDev~95~2~25450~111734-canvas-c1"
    )

    canvas = Mock(id="https://example.co/iiif/c12345")
    assert gmi.canvas_short_id(canvas) == "c12345"


def test_convert_attrdict():
    # should convert addict Dict into python dict
    attrdict = Dict({"key": "value"})
    assert attrdict.key == "value"
    encoder = AttrDictEncoder()
    new_dict = encoder.default(attrdict)
    assert new_dict["key"] == "value"


FIXTURE_DIR = Path(__file__).parent / "fixtures"
ONB_MANIFEST = FIXTURE_DIR / "iiif_v3_manifest_onb.json"
YALE_MANIFEST = FIXTURE_DIR / "iiif_v3_manifest_yale.json"


def test_get_iiif_v3_string():
    # plain string
    assert get_iiif_v3_string("text") == "text"
    # empty value
    assert get_iiif_v3_string(None) == ""
    assert get_iiif_v3_string({}) == ""

    language_map = {"de": ["Titel"], "en": ["Title"]}
    # should return value for active language
    activate("en")
    assert get_iiif_v3_string(language_map) == "Title"
    activate("de")
    assert get_iiif_v3_string(language_map) == "Titel"

    # unavailable language: prefer no-language value, then english
    activate("he")
    assert get_iiif_v3_string({"none": ["ONB"], "en": ["Austrian NL"]}) == "ONB"
    assert get_iiif_v3_string(language_map) == "Title"
    # no no-language or english value: return first available
    assert get_iiif_v3_string({"de": ["Titel"]}) == "Titel"

    # multiple values joined
    activate("en")
    assert get_iiif_v3_string({"en": ["one", "two"]}) == "one; two"


def test_is_iiif_v3():
    with open(ONB_MANIFEST) as manifestfile:
        assert is_iiif_v3(json.load(manifestfile))
    with open(YALE_MANIFEST) as manifestfile:
        # v3 context in a list of contexts
        assert is_iiif_v3(json.load(manifestfile))
    # v3 type without a context
    assert is_iiif_v3({"type": "Manifest"})
    # v2 manifest
    assert not is_iiif_v3(
        {
            "@context": "http://iiif.io/api/presentation/2/context.json",
            "@type": "sc:Manifest",
        }
    )


def test_geniza_iiif_presentation_v2_unchanged():
    # v2 content should pass through unconverted
    v2_manifest = {
        "@context": "http://iiif.io/api/presentation/2/context.json",
        "@id": "https://example.co/iiif/m1/manifest",
        "@type": "sc:Manifest",
        "label": "Test manifest",
        "sequences": [{"@type": "sc:Sequence", "canvases": []}],
    }
    manifest = GenizaIIIFPresentation(v2_manifest)
    assert manifest.type == "sc:Manifest"
    assert manifest.label == "Test manifest"
    assert manifest.sequences[0].canvases == []


def test_geniza_iiif_presentation_v3_onb():
    activate("en")
    manifest = GenizaIIIFPresentation.from_file(str(ONB_MANIFEST))
    assert manifest.type == "sc:Manifest"
    assert manifest.id == "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477"
    assert manifest.label.startswith("Ehevertrag (Ketubba)")
    # attribution from requiredStatement
    assert manifest.attribution == "Austrian National Library"
    # description from summary (only available in german)
    assert manifest.description.startswith("Digitalisierung")
    # default viewing direction, required for djiffy import
    assert manifest.viewingDirection == "left-to-right"
    # logo from provider
    assert manifest.logo == "https://api.onb.ac.at/logo.png"
    # metadata converted to label/value strings
    assert {"label": "IDNR", "value": "RZ00001091"} in manifest.metadata
    # seeAlso converted; format is optional in the source
    assert manifest.seeAlso[0].id == "https://data.onb.ac.at/rec/RZ00001091"
    assert manifest.seeAlso[0].format == ""
    # thumbnail with image service
    assert manifest.thumbnail.service.id == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )
    # canvases from v3 items
    canvases = manifest.sequences[0].canvases
    assert len(canvases) == 2
    canvas = canvases[0]
    assert canvas.type == "sc:Canvas"
    assert (
        canvas.id
        == "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477/canvas/3"
    )
    assert canvas.label == "3"
    assert canvas.width == 6488
    assert canvas.height == 5491
    # painting annotation converted to v2 image annotation
    image = canvas.images[0]
    assert image.type == "oa:Annotation"
    assert image.motivation == "sc:painting"
    assert image.on == canvas.id
    assert image.resource.format == "image/jpeg"
    assert image.resource.service.id == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )


def test_geniza_iiif_presentation_v3_yale():
    activate("en")
    manifest = GenizaIIIFPresentation.from_file(str(YALE_MANIFEST))
    assert manifest.type == "sc:Manifest"
    assert manifest.label == "Uncertain genre"
    assert manifest.attribution == "Yale University Library"
    canvases = manifest.sequences[0].canvases
    assert len(canvases) == 2
    # image service embedded in v2 form (ImageService2, @id) should work too
    assert canvases[0].images[0].resource.service.id == (
        "https://collections.library.yale.edu/iiif/2/33164296"
    )
    # thumbnail service id matches first canvas image, for djiffy thumbnail flag
    assert manifest.thumbnail.service.id == (
        "https://collections.library.yale.edu/iiif/2/33164296"
    )


def test_convert_iiif_v3_collection():
    collection = convert_iiif_v3_collection(
        {
            "@context": "http://iiif.io/api/presentation/3/context.json",
            "id": "https://example.co/iiif/collection/test",
            "type": "Collection",
            "label": {"none": ["Test collection"]},
            "items": [
                {
                    "id": "https://example.co/iiif/m1/manifest",
                    "type": "Manifest",
                    "label": {"none": ["First manifest"]},
                },
                {
                    "id": "https://example.co/iiif/collection/nested",
                    "type": "Collection",
                    "label": {"none": ["Nested collection"]},
                },
            ],
        }
    )
    assert collection["@type"] == "sc:Collection"
    assert collection["label"] == "Test collection"
    # only manifests are included, not nested collections
    assert collection["manifests"] == [
        {
            "@id": "https://example.co/iiif/m1/manifest",
            "@type": "sc:Manifest",
            "label": "First manifest",
        }
    ]


@pytest.mark.django_db
def test_manifestimporter_v3():
    # importing a v3 manifest should create djiffy manifest and canvases
    imported = GenizaManifestImporter().import_paths([str(ONB_MANIFEST)])
    assert len(imported) == 1
    manifest = imported[0]
    assert (
        manifest.uri == "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477"
    )
    assert manifest.label.startswith("Ehevertrag (Ketubba)")
    assert manifest.extra_data["attribution"] == "Austrian National Library"
    canvases = manifest.canvases.all()
    assert canvases.count() == 2
    assert canvases[0].label == "3"
    assert canvases[0].iiif_image_id == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )
    # first canvas image matches manifest thumbnail
    assert canvases[0].thumbnail
