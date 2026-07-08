import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from addict import Dict
from django.utils.translation import activate
from djiffy.models import Manifest
from piffle.iiif_dataclasses.presentation2 import Manifest2
from piffle.iiif_dataclasses.presentation3 import Manifest3
from piffle.utils import IIIFException

from geniza.corpus.iiif_utils import (
    AttrDictEncoder,
    GenizaManifestImporter,
    canvas_image_service_id,
    canvas_label,
    canvas_to_v2_dict,
    get_iiif_string,
    load_iiif,
    load_iiif_from_dict,
    manifest_attribution,
    manifest_canvases,
    manifest_label,
    manifest_logo,
    manifest_metadata,
    manifest_see_also,
    manifest_thumbnail_service_id,
    manifest_viewing_info,
    restore_at_fields,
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
CUDL_MANIFEST = str(FIXTURE_DIR / "iiif_v2_manifest_cudl.json")
ONB_MANIFEST = str(FIXTURE_DIR / "iiif_v3_manifest_onb.json")
YALE_MANIFEST = str(FIXTURE_DIR / "iiif_v3_manifest_yale.json")


def test_get_iiif_string_v3_language_map():
    # v3 language maps: prefer active language
    language_map = {"de": ["Titel"], "en": ["Title"]}
    activate("en")
    assert get_iiif_string(language_map) == "Title"
    activate("de")
    assert get_iiif_string(language_map) == "Titel"
    # unavailable language: prefer no-language value, then english
    activate("he")
    assert get_iiif_string({"none": ["ONB"], "en": ["Austrian NL"]}) == "ONB"
    assert get_iiif_string(language_map) == "Title"
    # no no-language or english value: first available
    assert get_iiif_string({"de": ["Titel"]}) == "Titel"
    # multiple values joined
    activate("en")
    assert get_iiif_string({"en": ["one", "two"]}) == "one; two"


def test_get_iiif_string_formatted_keys():
    # piffle 0.7 strips @-prefixes on load; handle both key forms
    activate("en")
    language_vals = [
        {"language": "de", "value": "Universitätsbibliothek Heidelberg"},
        {"language": "en", "value": "Heidelberg University Library"},
    ]
    assert get_iiif_string(language_vals) == "Heidelberg University Library"


def test_load_iiif():
    # should infer versions and return the appropriate dataclasses
    assert isinstance(load_iiif(CUDL_MANIFEST), Manifest2)
    assert isinstance(load_iiif(YALE_MANIFEST), Manifest3)
    assert isinstance(load_iiif(ONB_MANIFEST), Manifest3)
    # nonexistent local path should raise IIIFException, not a requests error
    with pytest.raises(IIIFException):
        load_iiif("/no/such/manifest.json")


def test_load_iiif_from_dict():
    manifest = load_iiif_from_dict(
        {
            "@context": "http://iiif.io/api/presentation/2/context.json",
            "@id": "urn:m1",
            "@type": "sc:Manifest",
            "label": "Test manifest",
        }
    )
    assert isinstance(manifest, Manifest2)
    assert manifest.id == "urn:m1"
    assert manifest.label == "Test manifest"
    with pytest.raises(IIIFException):
        load_iiif_from_dict({"type": "Bogus"})


def test_manifest_accessors_v2():
    activate("en")
    manifest = load_iiif(CUDL_MANIFEST)
    assert manifest_label(manifest) == "Legal document (Add.2586)"
    assert manifest_attribution(manifest).startswith(
        "Provided by Cambridge University Library"
    )
    assert manifest_viewing_info(manifest) == (None, "left-to-right")
    assert manifest_thumbnail_service_id(manifest) is None
    assert manifest_see_also(manifest) == [
        ("https://services.cudl.lib.cam.ac.uk/v1/metadata/tei/MS-ADD-02586/", "")
    ]
    assert manifest_metadata(manifest)["Origin Place"] == ["Fusṭāṭ"]
    canvases = manifest_canvases(manifest)
    assert len(canvases) == 2
    assert canvas_label(canvases[0]) == "1r"
    assert canvas_image_service_id(canvases[0]) == (
        "https://images.lib.cam.ac.uk/iiif/MS-ADD-02586-000-00001.jp2"
    )


def test_manifest_accessors_v3():
    activate("en")
    manifest = load_iiif(ONB_MANIFEST)
    assert manifest_label(manifest).startswith("Ehevertrag (Ketubba)")
    assert manifest_attribution(manifest) == "Austrian National Library"
    # v3 default viewing direction
    assert manifest_viewing_info(manifest) == (None, "left-to-right")
    assert manifest_thumbnail_service_id(manifest) == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )
    assert manifest_logo(manifest) == "https://api.onb.ac.at/logo.png"
    # seeAlso links without format
    assert ("https://data.onb.ac.at/rec/RZ00001091", "") in manifest_see_also(manifest)
    # metadata language maps flattened
    assert manifest_metadata(manifest)["IDNR"] == ["RZ00001091"]
    canvases = manifest_canvases(manifest)
    assert len(canvases) == 2
    assert canvas_label(canvases[0]) == "3"
    assert canvas_image_service_id(canvases[0]) == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )

    # yale embeds v2 image services (@id) in a v3 manifest
    yale = load_iiif(YALE_MANIFEST)
    assert manifest_attribution(yale) == "Yale University Library"
    assert canvas_image_service_id(manifest_canvases(yale)[0]) == (
        "https://collections.library.yale.edu/iiif/2/33164296"
    )


def test_canvas_to_v2_dict_v2():
    canvas = manifest_canvases(load_iiif(CUDL_MANIFEST))[0]
    v2_dict = canvas_to_v2_dict(canvas)
    assert v2_dict["@id"] == "http://cudl.lib.cam.ac.uk/iiif/MS-ADD-02586/canvas/1"
    assert v2_dict["@type"] == "sc:Canvas"
    assert v2_dict["label"] == "1r"
    assert v2_dict["width"] == 6324
    image = v2_dict["images"][0]
    assert image["motivation"] == "sc:painting"
    assert image["on"] == v2_dict["@id"]
    # @-prefixes restored on the passed-through resource
    assert image["resource"]["@type"] == "dctypes:Image"
    assert image["resource"]["service"]["@id"] == (
        "https://images.lib.cam.ac.uk/iiif/MS-ADD-02586-000-00001.jp2"
    )
    # piffle bookkeeping keys should not leak into the output
    assert "_at_fields" not in json.dumps(v2_dict)


def test_canvas_to_v2_dict_v3():
    activate("en")
    canvas = manifest_canvases(load_iiif(ONB_MANIFEST))[0]
    v2_dict = canvas_to_v2_dict(canvas)
    assert v2_dict["@id"] == (
        "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477/canvas/3"
    )
    assert v2_dict["label"] == "3"
    assert v2_dict["width"] == 6488
    assert v2_dict["height"] == 5491
    image = v2_dict["images"][0]
    assert image["@type"] == "oa:Annotation"
    assert image["motivation"] == "sc:painting"
    assert image["on"] == v2_dict["@id"]
    assert image["resource"]["format"] == "image/jpeg"
    assert image["resource"]["service"]["@id"] == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )


def test_restore_at_fields():
    formatted = {
        "_at_fields": ["id", "type"],
        "id": "urn:1",
        "type": "sc:Manifest",
        "label": "plain",
        "nested": [{"_at_fields": ["id"], "id": "urn:2", "profile": "level2"}],
    }
    restored = restore_at_fields(formatted)
    assert restored == {
        "@id": "urn:1",
        "@type": "sc:Manifest",
        "label": "plain",
        "nested": [{"@id": "urn:2", "profile": "level2"}],
    }


@pytest.mark.django_db
def test_manifestimporter_v2():
    # importing a v2 manifest from a local file should populate the db
    imported = GenizaManifestImporter().import_paths([CUDL_MANIFEST])
    assert len(imported) == 1
    manifest = imported[0]
    assert manifest.uri == "http://cudl.lib.cam.ac.uk/iiif/MS-ADD-02586"
    assert manifest.short_id == "MS-ADD-02586"
    assert manifest.label == "Legal document (Add.2586)"
    assert manifest.extra_data["attribution"].startswith(
        "Provided by Cambridge University Library"
    )
    assert manifest.metadata["Origin Place"] == ["Fusṭāṭ"]
    canvases = manifest.canvases.all()
    assert canvases.count() == 2
    assert canvases[0].label == "1r"
    assert canvases[0].iiif_image_id == (
        "https://images.lib.cam.ac.uk/iiif/MS-ADD-02586-000-00001.jp2"
    )

    # importing again without update should return the existing manifest
    imported_again = GenizaManifestImporter().import_paths([CUDL_MANIFEST])
    assert imported_again == [manifest]
    assert Manifest.objects.count() == 1


@pytest.mark.django_db
def test_manifestimporter_v3():
    # importing a v3 manifest should create djiffy manifest and canvases
    activate("en")
    imported = GenizaManifestImporter().import_paths([ONB_MANIFEST])
    assert len(imported) == 1
    manifest = imported[0]
    assert (
        manifest.uri == "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477"
    )
    assert manifest.label.startswith("Ehevertrag (Ketubba)")
    assert manifest.extra_data["attribution"] == "Austrian National Library"
    assert manifest.extra_data["logo"] == "https://api.onb.ac.at/logo.png"
    canvases = manifest.canvases.all()
    assert canvases.count() == 2
    assert canvases[0].label == "3"
    assert canvases[0].iiif_image_id == (
        "https://api.onb.ac.at/iiif/image/v3/1005D477/9v3kAB8F9BQruU1YHz8aLE"
    )
    # first canvas image matches manifest thumbnail
    assert canvases[0].thumbnail


def test_import_supported():
    importer = GenizaManifestImporter()
    # v2 manifest with viewing direction
    assert importer.import_supported(load_iiif(CUDL_MANIFEST))
    # v3 manifests use the default viewing direction
    assert importer.import_supported(load_iiif(ONB_MANIFEST))
    # v2 manifest without viewing hint or direction is not supported
    unsupported = load_iiif_from_dict(
        {
            "@context": "http://iiif.io/api/presentation/2/context.json",
            "@id": "urn:m1",
            "@type": "sc:Manifest",
            "label": "Test manifest",
        }
    )
    assert not importer.import_supported(unsupported)


@pytest.mark.django_db
def test_import_collection():
    # a v3 collection referencing the ONB manifest as a local file
    collection = load_iiif_from_dict(
        {
            "@context": "http://iiif.io/api/presentation/3/context.json",
            "id": "https://example.co/iiif/collection/test",
            "type": "Collection",
            "label": {"none": ["Test collection"]},
            "items": [
                {
                    "id": ONB_MANIFEST,
                    "type": "Manifest",
                    "label": {"none": ["ONB manifest"]},
                },
                {
                    "id": "https://example.co/iiif/collection/nested",
                    "type": "Collection",
                    "label": {"none": ["Nested collection: skipped"]},
                },
            ],
        }
    )
    imported = GenizaManifestImporter().import_collection(collection)
    assert len(imported) == 1
    assert (
        imported[0].uri
        == "https://api.onb.ac.at/iiif/presentation/v3/manifest/1005D477"
    )
