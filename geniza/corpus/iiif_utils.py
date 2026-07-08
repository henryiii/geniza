"""Local utilities for creating IIIF manifests and annotation lists"""

import json
from collections import OrderedDict

import requests
from addict import Dict
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Q
from django.utils.translation import get_language
from djiffy.importer import ManifestImporter
from djiffy.models import Canvas, Manifest, get_iiif_url
from piffle.iiif_dataclasses import MANIFEST2_CLASSES, MANIFEST3_CLASSES
from piffle.iiif_dataclasses.presentation2 import Collection2, Manifest2
from piffle.iiif_dataclasses.presentation3 import Canvas3, Collection3, Manifest3
from piffle.load_iiif import UnknownClassError, load_iiif_presentation
from piffle.presentation import IIIFPresentation
from piffle.utils import IIIFException, format_manifest

from geniza.common.utils import absolutize_url

# some of this could make sense to add to piffle,
# but let's develop it within this projet for now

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


def _language_values(language_map):
    """Values from a IIIF v3 language map, preferring the current django
    language, then values with no declared language, then English, then
    whatever is available."""
    for lang in [get_language(), "none", "en"]:
        if lang in language_map:
            return language_map[lang]
    # fall back to first available language
    return next(iter(language_map.values()), [])


def get_iiif_string(obj):
    """Handle iiif values which may be a single string, a list of
    language-specific strings (v2), or a language map (v3)"""

    # this should maybe be part of piffle or djiffy; consider moving later;
    # helpful to have django current language logic

    # if it's just a string, return it
    if isinstance(obj, str):
        return obj
    # v3 language map: {lang: [values]}
    elif isinstance(obj, dict):
        values = _language_values(obj)
        if isinstance(values, str):
            return values
        return "; ".join(values)
    # if it's a list of values with language codes, return the best option
    # NOTE: piffle 0.7 strips @ prefixes on load, so handle both key forms
    elif (
        isinstance(obj, list)
        and obj
        and ("@language" in obj[0] or "language" in obj[0])
    ):
        # convert into a language-value dictionary for easy lookup
        # NOTE: spec is more complicated than this, could be en-latn or similar.
        # Handle with simple case for now
        lang_val = {
            i.get("@language", i.get("language")): i.get("@value", i.get("value"))
            for i in obj
        }
        # return the value for the current django language
        lang = get_language()
        val = lang_val.get(lang, None)
        # if no value for current language and it is not english, try english next
        if not val and lang != "en":
            val = lang_val.get("en", None)

        # if we didn't find a value for current language or english, return the first value
        return val or obj[0].get("@value", obj[0].get("value"))
    # if it's a list of strings, return the first value
    elif isinstance(obj, list) and obj and isinstance(obj[0], str):
        return obj[0]


def load_iiif(path):
    """Load a IIIF Presentation resource (v2 or v3) from a file or url,
    inferring the presentation version; returns piffle presentation
    dataclasses (e.g. :class:`~piffle.iiif_dataclasses.presentation2.Manifest2`
    or :class:`~piffle.iiif_dataclasses.presentation3.Manifest3`).

    :raises: :class:`piffle.utils.IIIFException` if content cannot be
        loaded or is not recognized IIIF presentation content
    """
    try:
        return load_iiif_presentation(path, presentation_version="infer")
    except (UnknownClassError, KeyError) as err:
        raise IIIFException("Error parsing IIIF content at %s: %s" % (path, err))
    except (requests.exceptions.MissingSchema, requests.exceptions.InvalidURL):
        # piffle treats anything that is not a local file as a url;
        # normalize the requests error for a non-url path (parity with
        # the piffle 0.6 from_file_or_url behavior)
        raise IIIFException("File not found: %s" % path)


def load_iiif_from_dict(data):
    """Load a IIIF Presentation resource (v2 or v3) from an already-parsed
    dict; equivalent to :meth:`load_iiif` on the serialized JSON. (Piffle
    only supports loading from a file or url.)"""
    # serialize and re-parse to apply piffle's key formatting at every level
    formatted = json.loads(json.dumps(data), object_hook=format_manifest)
    resource_class = (MANIFEST2_CLASSES | MANIFEST3_CLASSES).get(formatted.get("type"))
    if resource_class is None:
        raise IIIFException("Unknown IIIF content type: %s" % formatted.get("type"))
    return resource_class(**formatted)


def _first(value):
    """IIIF v3 fields like body, service, and thumbnail may be a single
    resource or a list; return the first resource either way"""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _painting_bodies(canvas):
    """Generate (annotation, body) pairs for image content painted on a
    v3 canvas."""
    for page in canvas.items:
        for annotation in page.items:
            if annotation.motivation not in [None, "painting"]:
                continue
            body = _first(annotation.body)
            # for a choice between images, use the first one
            if body and body.get("type") == "Choice":
                body = _first(body.get("items"))
            if body:
                yield annotation, body


def manifest_canvases(manifest):
    """Canvases for a v2 or v3 manifest."""
    if isinstance(manifest, Manifest3):
        return manifest.items
    return manifest.sequences[0].canvases if manifest.sequences else []


def canvas_label(canvas):
    """Canvas label as a string (handles v3 language maps)."""
    return get_iiif_string(getattr(canvas, "label", "")) or ""


def manifest_label(manifest):
    """Manifest label as a string; multiple v2 labels are joined."""
    label = getattr(manifest, "label", None)
    if isinstance(label, list) and label and isinstance(label[0], str):
        return "; ".join(label)
    return get_iiif_string(label) or ""


def canvas_image_service_id(canvas):
    """IIIF image service id for the first image on a v2 or v3 canvas;
    None if the canvas has no image with an image service."""
    if isinstance(canvas, Canvas3):
        for annotation, body in _painting_bodies(canvas):
            service = _first(body.get("service"))
            if service:
                return service.get("id")
        return None
    if canvas.images:
        resource = canvas.images[0].resource or {}
        service = _first(resource.get("service"))
        if service:
            return service.get("id")
    return None


def manifest_attribution(manifest):
    """Manifest attribution (v2) or required statement value (v3) as a
    string; None if not present."""
    if isinstance(manifest, (Manifest3, Collection3)):
        statement = manifest.requiredStatement
        if statement and "value" in statement:
            return get_iiif_string(statement["value"])
        return None
    attribution = getattr(manifest, "attribution", None)
    return get_iiif_string(attribution) if attribution else None


def manifest_metadata(manifest):
    """Manifest metadata as an ordered dict of label -> list of values,
    as stored by djiffy on import."""
    metadata = OrderedDict()
    for item in getattr(manifest, "metadata", None) or []:
        label = get_iiif_string(item.get("label"))
        value = item.get("value")
        if isinstance(value, dict):
            # v3 language map; keep the values for the preferred language
            value = _language_values(value)
        if not isinstance(value, list):
            value = [value]
        metadata[label] = value
    return metadata


def manifest_see_also(manifest):
    """seeAlso links on a manifest as a list of (url, format) tuples."""
    see_also = getattr(manifest, "seeAlso", None)
    if not see_also:
        return []
    if isinstance(see_also, str):
        return [(see_also, "")]
    if isinstance(see_also, dict):
        see_also = [see_also]
    return [(entry.get("id"), entry.get("format", "")) for entry in see_also]


def manifest_logo(manifest):
    """Manifest logo; v3 provider logo url or raw v2 logo value."""
    if isinstance(manifest, (Manifest3, Collection3)):
        provider = _first(manifest.provider)
        if provider and provider.get("logo"):
            return _first(provider["logo"]).get("id")
        return None
    return getattr(manifest, "logo", None)


def manifest_license(manifest):
    """Manifest license (v2) or rights (v3)."""
    if isinstance(manifest, (Manifest3, Collection3)):
        return manifest.rights
    return getattr(manifest, "license", None)


def manifest_thumbnail_service_id(manifest):
    """Image service id (or plain image url) for a manifest thumbnail;
    None if the manifest has no thumbnail."""
    thumbnail = _first(getattr(manifest, "thumbnail", None))
    if not thumbnail:
        return None
    service = _first(thumbnail.get("service"))
    if service:
        return service.get("id")
    return thumbnail.get("id")


def manifest_viewing_info(manifest):
    """Viewing hint and direction for a v2 or v3 manifest. The v2
    viewingHint values are included in v3 behavior values, and v3 defines
    left-to-right as the default viewing direction."""
    if isinstance(manifest, (Manifest3, Collection3)):
        return (
            _first(manifest.behavior),
            manifest.viewingDirection or "left-to-right",
        )
    return (
        getattr(manifest, "viewingHint", None),
        getattr(manifest, "viewingDirection", None),
    )


def restore_at_fields(value):
    """Recursively restore the @-prefixes piffle strips from keys on load
    (@id -> id, etc; recorded in _at_fields), to produce valid IIIF v2
    JSON again."""
    if isinstance(value, dict):
        at_fields = value.get("_at_fields", [])
        return {
            ("@%s" % key if key in at_fields else key): restore_at_fields(val)
            for key, val in value.items()
            if key not in ["_at_fields", "_underscore_fields"]
        }
    if isinstance(value, list):
        return [restore_at_fields(item) for item in value]
    return value


def canvas_to_v2_dict(canvas):
    """Convert a piffle v2 or v3 canvas to a IIIF Presentation v2 canvas
    dict, for embedding in locally generated v2 manifests."""
    v2_canvas = {
        "@id": canvas.id,
        "@type": "sc:Canvas",
        "label": canvas_label(canvas),
    }
    for dimension in ["width", "height"]:
        value = getattr(canvas, dimension, None)
        if value is not None:
            v2_canvas[dimension] = value

    images = []
    if isinstance(canvas, Canvas3):
        for annotation, body in _painting_bodies(canvas):
            resource = {"@id": body.get("id"), "@type": "dctypes:Image"}
            for field in ["format", "width", "height"]:
                if field in body:
                    resource[field] = body[field]
            service = _first(body.get("service"))
            if service:
                resource["service"] = {
                    "@id": service.get("id"),
                    "profile": service.get("profile", ""),
                }
            image = {
                "@type": "oa:Annotation",
                "motivation": "sc:painting",
                "resource": resource,
                "on": canvas.id,
            }
            if annotation.id:
                image["@id"] = annotation.id
            images.append(image)
    else:
        for annotation in canvas.images:
            image = {
                "@type": "oa:Annotation",
                "motivation": getattr(annotation, "motivation", "sc:painting"),
                "resource": restore_at_fields(annotation.resource or {}),
                "on": annotation.on or canvas.id,
            }
            if annotation.id:
                image["@id"] = annotation.id
            images.append(image)
    v2_canvas["images"] = images
    return v2_canvas


class GenizaManifestImporter(ManifestImporter):
    """Extend :class:`djiffy.importer.ManifestImporter` to customize
    canvas id logic for remixed PGP manifests, and to support IIIF
    Presentation v3 content by reimplementing the import logic on the
    piffle 0.7 dataclass API (djiffy only supports v2; this could move
    to djiffy once the new piffle API stabilizes)."""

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

    def import_paths(self, paths):
        """Import a list of paths - file or url, collection or manifest.
        Returns a list of imported manifests (includes previously
        imported objects for the requested URIs, if already in the
        database)."""
        imported = []
        for path in paths:
            try:
                manifest = load_iiif(path)
            except IIIFException as err:
                self.error_msg(str(err))
                continue

            if isinstance(manifest, (Collection2, Collection3)):
                collection_imported = self.import_collection(manifest)
                if collection_imported:
                    imported.extend(collection_imported)
            elif isinstance(manifest, (Manifest2, Manifest3)):
                imported_manifest = self.import_manifest(manifest, path)
                if imported_manifest:
                    imported.append(imported_manifest)
            else:
                self.error_msg("%s is not a manifest or collection; skipping" % path)
        return imported

    def import_supported(self, manifest):
        """Check if import is supported (currently limited to paged or
        individuals, left-to-right or right-to-left content)."""
        # if import check is disabled, bypass checks and return true
        if not self.check_import_supported:
            return True

        view_hint, view_direction = manifest_viewing_info(manifest)
        if view_hint in ["paged", "individuals"] or view_direction in [
            "left-to-right",
            "right-to-left",
        ]:
            return True

        self.error_msg(
            "Currently import only supports paged or individuals, left-to-right manifests; skipping %s (hint: %s, direction: %s)"
            % (manifest.id, view_hint, view_direction)
        )
        return False

    @staticmethod
    def _uri_query(uri):
        """Filter on a uri, matching either http or https form."""
        base_uri = str(uri).removeprefix("https://").removeprefix("http://")
        return Q(uri="http://%s" % base_uri) | Q(uri="https://%s" % base_uri)

    def import_manifest(self, manifest, path):
        """Process a single IIIF manifest (v2 or v3, as piffle presentation
        dataclasses) and create :class:`~djiffy.models.Manifest` and
        :class:`~djiffy.models.Canvas` objects.

        :param manifest: :class:`~piffle.iiif_dataclasses.presentation2.Manifest2`
            or :class:`~piffle.iiif_dataclasses.presentation3.Manifest3`
        :param path: file or url import path
        """
        self.output("Importing %s" % path)

        # flag to indicate if we are updating an existing record
        update_existing = False

        # check if manifest with uri identifier has already been imported
        if str(manifest.id).startswith("http"):
            db_manifest = Manifest.objects.filter(self._uri_query(manifest.id)).first()
        else:
            db_manifest = Manifest.objects.filter(uri=manifest.id).first()
        if db_manifest:
            if self.update:
                update_existing = True
            else:
                self.error_msg(
                    "%s has already been imported; use --update to request update"
                    % path
                )
                return db_manifest
        # check if the type of manifest is supported
        if not self.import_supported(manifest):
            return

        canvases = manifest_canvases(manifest)
        if not canvases:
            self.error_msg("%s has no canvases; skipping" % path)
            return

        # create a new manifest if not updating a previous import
        if not update_existing:
            db_manifest = Manifest()
            db_manifest.uri = manifest.id
            db_manifest.short_id = manifest.short_id
        db_manifest.label = manifest_label(manifest)
        metadata = manifest_metadata(manifest)
        if metadata:
            db_manifest.metadata = metadata

        # if manifest has any seeAlso links, store the urls;
        # if format is JSON, fetch it and store in the extra data
        # NOTE: primary reason for this is to store the ARK identifier
        # if there is one, since that will be more permanent than
        # the manifest id; extra data may also include important
        # rights information
        see_also = manifest_see_also(manifest)
        if see_also:
            db_manifest.extra_data = OrderedDict()
            for url, link_format in see_also:
                db_manifest.extra_data[url] = {}
                if link_format == "application/ld+json":
                    response = get_iiif_url(url)
                    db_manifest.extra_data[url] = response.json()

        # also check for logo, license, and attribution and add to extra data
        for field, value in [
            ("logo", manifest_logo(manifest)),
            ("license", manifest_license(manifest)),
            ("attribution", manifest_attribution(manifest)),
        ]:
            if value:
                db_manifest.extra_data[field] = value

        db_manifest.save()

        thumbnail_id = manifest_thumbnail_service_id(manifest)

        # create a db canvas element for each canvas
        for order, canvas in enumerate(canvases):
            db_canvas = None
            # when updating an existing manifest, look for existing canvas
            if update_existing:
                if str(canvas.id).startswith("http"):
                    db_canvas = db_manifest.canvases.filter(
                        self._uri_query(canvas.id)
                    ).first()
                else:
                    db_canvas = Canvas.objects.filter(uri=canvas.id).first()
            if not db_canvas:
                # otherwise, create a new canvas (new import or updating
                # a manifest where this canvas did not previously exist)
                db_canvas = Canvas(manifest=db_manifest)

            # only support single image per canvas for now
            image_id = canvas_image_service_id(canvas)
            if not image_id:
                self.error_msg(
                    "No IIIF image found for canvas %s; skipping" % canvas.id
                )
                continue

            db_canvas.order = order
            db_canvas.label = canvas_label(canvas)
            # keep canvas id to obscure image id if necessary for security
            db_canvas.uri = canvas.id
            # get short id (extensible for subclasses)
            db_canvas.short_id = self.canvas_short_id(canvas)
            db_canvas.iiif_image_id = image_id
            # check if this page is the thumbnail image
            if thumbnail_id is not None and image_id == thumbnail_id:
                db_canvas.thumbnail = True

            # include other fields as extra_data for now
            for field in ["rendering", "width", "height"]:
                value = getattr(canvas, field, None)
                if value is not None:
                    db_canvas.extra_data[field] = value
            db_canvas.save()

        # if updating, check for previously imported canvases that are no
        # longer present
        if update_existing:
            # get a list of all ids in the db
            all_ids = db_manifest.canvases.all().values_list("uri", flat=True)
            # get all ids in the current manifest
            current_ids = [canvas.id for canvas in canvases]
            # identify outdated ids in the database but not the manifest
            outdated_ids = set(all_ids).difference(set(current_ids))
            if outdated_ids:
                outdated_canvases = db_manifest.canvases.filter(uri__in=outdated_ids)
                if outdated_canvases:
                    self.output(
                        "Updating %s; removing %d canvases no longer included"
                        % (manifest.id, len(outdated_canvases))
                    )
                    outdated_canvases.delete()

        # return the manifest db object that was created
        return db_manifest

    def import_collection(self, collection):
        """Process a single IIIF collection (v2 or v3) and import
        all manifests referenced in the collection."""
        if isinstance(collection, Collection3):
            # v3 collection items are not parsed into dataclasses by piffle
            manifest_refs = [
                (item.get("id"), get_iiif_string(item.get("label")))
                for item in collection.items
                if item.get("type") == "Manifest"
            ]
        else:
            manifest_refs = [
                (brief.id, manifest_label(brief)) for brief in collection.manifests
            ]

        imported = []
        for uri, label in manifest_refs:
            self.output('Importing "%s" %s' % (label, uri))
            try:
                manifest = load_iiif(uri)
            except IIIFException as err:
                self.error_msg(str(err))
                continue
            db_manifest = self.import_manifest(manifest, uri)
            if db_manifest:
                imported.append(db_manifest)
        return imported
