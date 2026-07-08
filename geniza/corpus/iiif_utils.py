"""Local utilities for creating IIIF manifests and annotation lists"""

from addict import Dict
from django.core.serializers.json import DjangoJSONEncoder
from django.utils.translation import get_language
from djiffy.importer import ManifestImporter
from piffle.presentation import IIIFException, IIIFPresentation

from geniza.common.utils import absolutize_url

# some of this could make sense to add to piffle,
# but let's develop it within this projet for now

IIIF_PRESENTATION_2_CONTEXT = "http://iiif.io/api/presentation/2/context.json"
IIIF_PRESENTATION_3_CONTEXT = "http://iiif.io/api/presentation/3/context.json"

# starting point for an empty manifest
base_manifest = {
    "@context": "http://iiif.io/api/presentation/2/context.json",
    "@type": "sc:Manifest",
    "viewingDirection": "left-to-right",
    "attribution": "",
}


def new_iiif_manifest():
    return IIIFPresentation(base_manifest.copy())


base_annotation_list = {
    "@context": "http://iiif.io/api/presentation/2/context.json",
    "@type": "sc:AnnotationList",
}


def new_annotation_list():
    # create outer annotation list structure
    # this is not strictly a presentation object, but
    # the behavior is useful (@context, @id, attrdict)
    return IIIFPresentation(base_annotation_list.copy())


# starting point for an empty canvas
base_canvas = {
    "@context": "http://iiif.io/api/presentation/2/context.json",
    "@type": "sc:Canvas",
}


def new_iiif_canvas():
    # create IIIF canvas structure
    return IIIFPresentation(base_canvas.copy())


# try using a generic empty canvas id
EMPTY_CANVAS_ID = "/iiif/canvas/empty/"


def empty_iiif_canvas():
    canvas = new_iiif_canvas()
    canvas.id = absolutize_url(EMPTY_CANVAS_ID)
    # set sizes (these are arbitrary)
    canvas.width = 3200
    canvas.height = 4000
    canvas.label = "image unavailable"
    return canvas


class AttrDictEncoder(DjangoJSONEncoder):
    # make attrdict json-serializable
    def default(self, obj):
        if isinstance(obj, Dict):
            return dict(obj)
        return super().default(obj)


def get_iiif_string(obj):
    """Handle iiif values which may be a single string or maybe a list of language-specific strings"""

    # this should maybe be part of piffle or djiffy; consider moving later;
    # helpful to have django current language logic

    # if it's just a string, return it
    if isinstance(obj, str):
        return obj
    # if it's a list of values with language codes, return the best option
    elif isinstance(obj, list) and "@language" in obj[0]:
        # convert into a language-value dictionary for easy lookup
        # NOTE: spec is more complicated than this, could be en-latn or similar.
        # Handle with simple case for now
        lang_val = {i["@language"]: i["@value"] for i in obj}
        # return the value for the current django language
        lang = get_language()
        val = lang_val.get(lang, None)
        # if no value for current language and it is not english, try english next
        if not val and lang != "en":
            val = lang_val.get("en", None)

        # if we didn't find a value for current language or english, return the first value
        return val or obj[0]["@value"]
    # if it's a list of strings, return the first value
    elif isinstance(obj, list) and obj and isinstance(obj[0], str):
        return obj[0]


def get_iiif_v3_string(value):
    """Flatten a IIIF Presentation v3 language map (or plain string) into a
    single string, preferring the current django language, then values with
    no declared language, then English, then whatever is available."""
    if isinstance(value, str):
        return value
    if not value:
        return ""
    for lang in [get_language(), "none", "en"]:
        if lang in value:
            values = value[lang]
            break
    else:
        values = next(iter(value.values()))
    if isinstance(values, str):
        return values
    return "; ".join(values)


def _v3_id(resource):
    """identifier for a v3 resource; handles v2 resources embedded in v3
    manifests (e.g. ImageService2), which use @id instead of id"""
    return resource.get("id") or resource.get("@id")


def _v3_first(value):
    """v3 fields like body, service, and thumbnail may be a single resource
    or a list; return the first resource either way"""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _v3_service_to_v2(service):
    """convert a v3 image service reference to v2 structure"""
    v2_service = {"@id": _v3_id(service)}
    if "profile" in service:
        v2_service["profile"] = service["profile"]
    return v2_service


def convert_iiif_v3_canvas(canvas):
    """Convert a IIIF Presentation v3 canvas (as a dict) to the equivalent
    v2 structure."""
    canvas_id = _v3_id(canvas)
    v2_canvas = {
        "@id": canvas_id,
        "@type": "sc:Canvas",
        "label": get_iiif_v3_string(canvas.get("label")),
    }
    for field in ["width", "height", "rendering"]:
        if field in canvas:
            v2_canvas[field] = canvas[field]

    images = []
    # v3 canvas content: items = annotation pages, each with annotations
    for page in canvas.get("items") or []:
        for annotation in page.get("items") or []:
            if annotation.get("motivation") not in [None, "painting"]:
                continue
            body = _v3_first(annotation.get("body"))
            if not body:
                continue
            # for a choice between images, use the first one
            if body.get("type") == "Choice":
                body = _v3_first(body.get("items"))
                if not body:
                    continue
            resource = {"@id": _v3_id(body), "@type": "dctypes:Image"}
            for field in ["format", "width", "height"]:
                if field in body:
                    resource[field] = body[field]
            service = _v3_first(body.get("service"))
            if service:
                resource["service"] = _v3_service_to_v2(service)
            images.append(
                {
                    "@id": _v3_id(annotation),
                    "@type": "oa:Annotation",
                    "motivation": "sc:painting",
                    "resource": resource,
                    "on": canvas_id,
                }
            )
    v2_canvas["images"] = images
    return v2_canvas


def convert_iiif_v3_manifest(manifest):
    """Convert a IIIF Presentation v3 manifest (as a dict, e.g. parsed JSON)
    to the equivalent v2 structure used by the rest of the codebase."""
    v2 = {
        "@context": IIIF_PRESENTATION_2_CONTEXT,
        "@id": _v3_id(manifest),
        "@type": "sc:Manifest",
        "label": get_iiif_v3_string(manifest.get("label")),
        # v3 defines left-to-right as the default viewing direction;
        # djiffy requires a viewing direction or hint to allow import
        "viewingDirection": manifest.get("viewingDirection", "left-to-right"),
    }
    if "behavior" in manifest:
        # v3 behavior values include the v2 viewingHint values (paged, etc)
        v2["viewingHint"] = _v3_first(manifest["behavior"])
    if "summary" in manifest:
        v2["description"] = get_iiif_v3_string(manifest["summary"])
    if "metadata" in manifest:
        v2["metadata"] = [
            {
                "label": get_iiif_v3_string(item.get("label")),
                "value": get_iiif_v3_string(item.get("value")),
            }
            for item in manifest["metadata"]
        ]
    # v2 attribution is v3 requiredStatement
    required_statement = manifest.get("requiredStatement")
    if required_statement:
        v2["attribution"] = get_iiif_v3_string(required_statement.get("value"))
    # v2 license is v3 rights
    if "rights" in manifest:
        v2["license"] = manifest["rights"]
    provider = _v3_first(manifest.get("provider"))
    if provider and provider.get("logo"):
        v2["logo"] = _v3_id(_v3_first(provider["logo"]))
    if "seeAlso" in manifest:
        see_also = manifest["seeAlso"]
        if isinstance(see_also, dict):
            see_also = [see_also]
        v2["seeAlso"] = [
            {"@id": _v3_id(entry), "format": entry.get("format", "")}
            for entry in see_also
        ]
    thumbnail = _v3_first(manifest.get("thumbnail"))
    if thumbnail:
        v2_thumbnail = {"@id": _v3_id(thumbnail)}
        service = _v3_first(thumbnail.get("service"))
        if service:
            v2_thumbnail["service"] = _v3_service_to_v2(service)
        v2["thumbnail"] = v2_thumbnail
    # v3 items (canvases) become the canvases of a single v2 sequence
    v2["sequences"] = [
        {
            "@type": "sc:Sequence",
            "canvases": [
                convert_iiif_v3_canvas(canvas) for canvas in manifest.get("items") or []
            ],
        }
    ]
    return v2


def convert_iiif_v3_collection(collection):
    """Convert a IIIF Presentation v3 collection (as a dict) to the
    equivalent v2 structure."""
    return {
        "@context": IIIF_PRESENTATION_2_CONTEXT,
        "@id": _v3_id(collection),
        "@type": "sc:Collection",
        "label": get_iiif_v3_string(collection.get("label")),
        "manifests": [
            {
                "@id": _v3_id(item),
                "@type": "sc:Manifest",
                "label": get_iiif_v3_string(item.get("label")),
            }
            for item in collection.get("items") or []
            if item.get("type") == "Manifest"
        ],
    }


def is_iiif_v3(resource):
    """Check whether a IIIF resource (as a dict, before any piffle key
    renaming) is IIIF Presentation v3 content."""
    context = resource.get("@context", [])
    if isinstance(context, str):
        context = [context]
    # check declared context; fall back on v3 type values, which are
    # unprefixed (v2 uses sc:Manifest / sc:Collection)
    return IIIF_PRESENTATION_3_CONTEXT in context or resource.get("type") in [
        "Manifest",
        "Collection",
    ]


class GenizaIIIFPresentation(IIIFPresentation):
    """:class:`~piffle.presentation.IIIFPresentation` that converts IIIF
    Presentation v3 manifests and collections to the v2 structure expected
    by the rest of the codebase (piffle and djiffy only support v2)."""

    def __init__(self, *args, **kwargs):
        if args and isinstance(args[0], dict) and is_iiif_v3(args[0]):
            resource = args[0]
            if resource.get("type") == "Collection":
                resource = convert_iiif_v3_collection(resource)
            else:
                resource = convert_iiif_v3_manifest(resource)
            args = (resource,) + args[1:]
        super().__init__(*args, **kwargs)


class GenizaManifestImporter(ManifestImporter):
    """Extend :class:`djiffy.importer.ManifestImporter` to customize
    canvas id logic for remixed PGP manifests and to support importing
    IIIF Presentation v3 content."""

    # import_paths and import_collection are copied from djiffy, modified
    # to load content with GenizaIIIFPresentation so that v3 manifests
    # are converted to the v2 structure djiffy expects; can be removed
    # if/when djiffy supports v3 directly

    def import_paths(self, paths):
        """Import a list of paths - file or url, collection or manifest.
        Returns a list of imported manifests (includes previously
        imported objects for the requested URIs, if already in the database)."""
        imported = []
        for path in paths:
            try:
                manifest = GenizaIIIFPresentation.from_file_or_url(path)
            except IIIFException as err:
                self.error_msg(str(err))
                continue

            if manifest.type == "sc:Collection":
                collection_imported = self.import_collection(manifest)
                if collection_imported:
                    imported.extend(collection_imported)

            if manifest.type == "sc:Manifest":
                imported_manifest = self.import_manifest(manifest, path)
                if imported_manifest:
                    imported.append(imported_manifest)
        return imported

    def import_collection(self, manifest):
        """Process a single IIIF collection and import
        all supported manifests referenced in the collection.

        :param manifest: :class:`GenizaIIIFPresentation`
        """
        if manifest.type == "sc:Collection":
            # import all manifests in the collection
            imported = []
            for brief_manifest in manifest.manifests:
                # check if content is supported
                if hasattr(brief_manifest, "viewingHint") or hasattr(
                    brief_manifest, "viewingDirection"
                ):
                    if not self.import_supported(brief_manifest):
                        continue
                self.output(
                    'Importing "%s" %s'
                    % (brief_manifest.first_label, brief_manifest.id)
                )

                try:
                    manifest = GenizaIIIFPresentation.from_file_or_url(
                        brief_manifest.id
                    )
                except IIIFException as err:
                    manifest = None
                    self.error_msg(str(err))

                if manifest:
                    db_manifest = self.import_manifest(manifest, brief_manifest.id)
                    imported.append(db_manifest)

            return imported

    def canvas_short_id(self, canvas):
        """Revise default canvas short id logic. Bcause we are remixing
        Manchester canvases, the default behavior which uses the last
        portion of the canvas id, does not result in unique id
        within the manifest (repeated c1 ids). Revise for those
        URLs only to use more of the URI, including the item/manifest id
        to guarantee uniqueness."""

        # use uri portion starting with manchester manifest id
        if "Manchester" in canvas.id:
            return canvas.id.rsplit("servlet/iiif/m/", 1)[1].replace("/", "-")

        # otherwise, use default behavior
        return super().canvas_short_id(canvas)
