"""Download a remote Meshy asset, convert it to USD if needed, and add it
as a reference to the current stage.

Flow
----
1. Stream-download ``url`` to a tempfile (extension inferred from ``fmt``).
2. If the file is already a USD variant (`.usd` / `.usda` / `.usdc` / `.usdz`),
   use it as-is. Otherwise kick off ``omni.kit.asset_converter`` to produce
   a sibling ``.usd`` file.
3. Create an Xform prim at ``/World/<slug>`` on the active stage and
   attach the USD path as a reference.

Returns the prim path that was created so the HTTP response can surface it.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path

import aiohttp
import omni.kit.asset_converter as asset_converter
import omni.usd
from pxr import Sdf, Semantics, Usd, UsdGeom, UsdPhysics, UsdShade

try:
    from pxr import UsdSemantics
except ImportError:  # Older Isaac / Kit builds expose only legacy SemanticsAPI.
    UsdSemantics = None

_LOGGER = logging.getLogger("ai.meshy.bridge.importer")

_USD_EXTENSIONS = {".usd", ".usda", ".usdc", ".usdz"}
_DOWNLOAD_TIMEOUT_SEC = 300  # 5 min — covers large textured models on slow links
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_]")
_SAFE_FIRST_CHAR_RE = re.compile(r"^[A-Za-z_]")
_QCODE_RE = re.compile(r"^Q[1-9][0-9]*$")

_BODY_TYPES = {"dynamic", "kinematic", "static"}
_COLLISION_APPROXIMATIONS = {
    "convexHull",
    "convexDecomposition",
    "meshSimplification",
    "boundingCube",
    "boundingSphere",
    "none",
}
_DYNAMIC_COLLISION_APPROXIMATIONS = {
    "convexHull",
    "convexDecomposition",
    "boundingCube",
    "boundingSphere",
}
_SEMANTIC_TAXONOMIES = {"class", "wikidata_qcode"}


async def import_asset_into_stage(
    url: str,
    fmt: str,
    name: str = "",
    sim_ready: dict | None = None,
) -> str:
    """Download + import and return the created prim's SdfPath as a string."""

    if sim_ready is not None:
        sim_ready = _validate_sim_ready_params(sim_ready)

    local_path = await _download_to_tempfile(url, fmt)
    usd_path = await _ensure_usd(local_path)
    return _attach_to_stage(usd_path, name=name, sim_ready=sim_ready)


# ---- download ---------------------------------------------------------


async def _download_to_tempfile(url: str, fmt: str) -> Path:
    suffix = f".{fmt.lstrip('.')}" if fmt else ".bin"
    fd, tmp_name = tempfile.mkstemp(prefix="meshy_", suffix=suffix)
    os.close(fd)
    target = Path(tmp_name)

    timeout = aiohttp.ClientTimeout(total=_DOWNLOAD_TIMEOUT_SEC)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            with target.open("wb") as handle:
                async for chunk in resp.content.iter_chunked(1 << 16):
                    handle.write(chunk)

    _LOGGER.info("downloaded %s → %s (%d bytes)", url, target, target.stat().st_size)
    return target


# ---- conversion -------------------------------------------------------


async def _ensure_usd(local_path: Path) -> Path:
    if local_path.suffix.lower() in _USD_EXTENSIONS:
        return local_path

    out_path = local_path.with_suffix(".usd")
    context = asset_converter.AssetConverterContext()
    context.ignore_materials = False
    context.ignore_animations = False
    context.single_mesh = False
    context.export_preview_surface = True

    instance = asset_converter.get_instance()
    task = instance.create_converter_task(
        str(local_path), str(out_path), None, context
    )
    success = await task.wait_until_finished()
    if not success:
        raise RuntimeError(
            f"asset_converter failed: {task.get_error_message()} "
            f"(source={local_path})"
        )
    _LOGGER.info("converted %s → %s", local_path, out_path)
    return out_path


# ---- stage attach -----------------------------------------------------


def _attach_to_stage(
    usd_path: Path, name: str = "", sim_ready: dict | None = None
) -> str:
    """Reference the USD asset under /World/<slug> and return the prim path."""
    stage = omni.usd.get_context().get_stage()
    if stage is None:
        raise RuntimeError("no active USD stage — open or create one first")

    ref_layer = Sdf.Layer.FindOrOpen(str(usd_path))
    if ref_layer is None:
        raise RuntimeError(f"failed to open USD layer: {usd_path}")
    if not ref_layer.defaultPrim:
        raise RuntimeError(
            f"USD layer {usd_path} has no defaultPrim — the source needs a "
            "single root prim marked as the default prim to be referenceable"
        )

    if not stage.GetPrimAtPath("/World"):
        UsdGeom.Xform.Define(stage, Sdf.Path("/World"))

    wrapper_path = _make_unique_wrapper_path(stage, name)
    wrapper_xform = UsdGeom.Xform.Define(stage, wrapper_path)

    try:
        src_stage = Usd.Stage.Open(str(usd_path))
        ref_up = (
            UsdGeom.GetStageUpAxis(src_stage) if src_stage else UsdGeom.Tokens.y
        ) or UsdGeom.Tokens.y
        ref_mpu = (
            UsdGeom.GetStageMetersPerUnit(src_stage) if src_stage else 1.0
        ) or 1.0
    except Exception:  # noqa: BLE001
        ref_up, ref_mpu = UsdGeom.Tokens.y, 1.0
    try:
        stage_up = UsdGeom.GetStageUpAxis(stage) or UsdGeom.Tokens.z
        stage_mpu = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
    except Exception:  # noqa: BLE001
        stage_up, stage_mpu = UsdGeom.Tokens.z, 1.0

    if ref_up == UsdGeom.Tokens.y and stage_up == UsdGeom.Tokens.z:
        wrapper_xform.AddRotateXOp().Set(90.0)

    wrapper_xform.GetPrim().GetReferences().AddReference(str(usd_path))
    _LOGGER.info("attached %s as %s", usd_path, wrapper_path)

    scale = _resolve_scale(
        wrapper_xform.GetPrim(),
        ref_mpu=ref_mpu,
        stage_mpu=stage_mpu,
        height_meters=(sim_ready or {}).get("heightMeters"),
    )
    if abs(scale - 1.0) > 1e-6:
        wrapper_xform.AddScaleOp().Set((scale, scale, scale))

    if sim_ready:
        _apply_sim_ready(wrapper_xform.GetPrim(), sim_ready)

    return str(wrapper_path)


def _make_unique_wrapper_path(stage: Usd.Stage, name: str) -> Sdf.Path:
    """Return a valid, unused `/World/<slug>` path for the imported asset."""
    slug = _SAFE_NAME_RE.sub("_", name).strip("_") if name else ""
    if slug and not _SAFE_FIRST_CHAR_RE.match(slug):
        slug = f"Meshy_{slug}"
    if not slug:
        slug = f"Meshy_{uuid.uuid4().hex[:8]}"

    candidate = slug
    suffix = 2
    while stage.GetPrimAtPath(f"/World/{candidate}"):
        candidate = f"{slug}_{suffix}"
        suffix += 1

    return Sdf.Path(f"/World/{candidate}")


def _resolve_scale(
    wrapper_prim: Usd.Prim,
    *,
    ref_mpu: float,
    stage_mpu: float,
    height_meters: float | None,
) -> float:
    """Pick the wrapper's uniform scale.

    If `height_meters` is set, measure the post-reference bounding box and
    scale so the world-space Z extent equals the requested height. Otherwise
    fall back to the `metersPerUnit` ratio between the source layer and the
    active stage.
    """
    if height_meters and float(height_meters) > 0:
        try:
            bbox_cache = UsdGeom.BBoxCache(
                Usd.TimeCode.Default(), includedPurposes=[UsdGeom.Tokens.default_]
            )
            bbox = bbox_cache.ComputeWorldBound(wrapper_prim).ComputeAlignedRange()
            extent_z = bbox.GetMax()[2] - bbox.GetMin()[2]
        except Exception:  # noqa: BLE001
            extent_z = 0.0
        if extent_z > 1e-6:
            return float(height_meters) / (extent_z * (stage_mpu or 1.0))
        _LOGGER.warning(
            "height: could not measure bbox.z on %s; falling back to unit scale",
            wrapper_prim.GetPath(),
        )

    return ref_mpu / stage_mpu if stage_mpu else 1.0


# ---- sim-ready (UsdPhysics) -------------------------------------------


def _validate_sim_ready_params(params: dict) -> dict:
    """Normalize and validate the webapp Sim-Ready payload.

    Validation happens before network / conversion work so request-shape errors
    are reported as HTTP 400 by server.py instead of runtime import failures.
    """
    if not isinstance(params, dict):
        raise ValueError("simReady must be an object")

    normalized = dict(params)

    body_type = str(params.get("bodyType") or "dynamic").lower()
    if body_type not in _BODY_TYPES:
        raise ValueError(
            "unsupported simReady.bodyType: "
            f"{body_type}; expected one of {sorted(_BODY_TYPES)}"
        )
    normalized["bodyType"] = body_type

    approximation = str(params.get("collisionApproximation") or "convexHull")
    if approximation not in _COLLISION_APPROXIMATIONS:
        raise ValueError(
            "unsupported simReady.collisionApproximation: "
            f"{approximation}; expected one of {sorted(_COLLISION_APPROXIMATIONS)}"
        )
    if (
        body_type == "dynamic"
        and approximation not in _DYNAMIC_COLLISION_APPROXIMATIONS
    ):
        raise ValueError(
            "simReady.collisionApproximation "
            f"'{approximation}' is not supported for dynamic bodies"
        )
    normalized["collisionApproximation"] = approximation

    for field in ("mass", "density", "heightMeters"):
        if params.get(field) is not None:
            normalized[field] = _positive_float(params[field], f"simReady.{field}")

    semantic_labels = _normalize_semantic_labels(params)
    if semantic_labels:
        normalized["semanticLabels"] = semantic_labels
        class_labels = next(
            (
                entry["labels"]
                for entry in semantic_labels
                if entry["taxonomy"] == "class"
            ),
            [],
        )
        if class_labels:
            normalized["semanticClass"] = class_labels[0]
    else:
        normalized.pop("semanticLabels", None)

    return normalized


def _positive_float(value: object, field_name: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a positive number") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} must be a positive number")
    return parsed


def _normalize_semantic_labels(params: dict) -> list[dict[str, list[str]]]:
    labels_by_taxonomy: dict[str, list[str]] = {
        "class": [],
        "wikidata_qcode": [],
    }

    raw_entries = params.get("semanticLabels") or []
    if not isinstance(raw_entries, list):
        raise ValueError("simReady.semanticLabels must be an array")

    for index, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            raise ValueError(f"simReady.semanticLabels[{index}] must be an object")

        taxonomy = str(entry.get("taxonomy") or "").strip()
        if taxonomy not in _SEMANTIC_TAXONOMIES:
            raise ValueError(
                f"unsupported simReady.semanticLabels[{index}].taxonomy: {taxonomy}"
            )

        raw_labels = entry.get("labels")
        if not isinstance(raw_labels, list):
            raise ValueError(
                f"simReady.semanticLabels[{index}].labels must be an array"
            )

        for label_index, raw_label in enumerate(raw_labels):
            if not isinstance(raw_label, str):
                raise ValueError(
                    "simReady.semanticLabels"
                    f"[{index}].labels[{label_index}] must be a string"
                )
            label = raw_label.strip()
            if not label:
                continue
            if taxonomy == "wikidata_qcode" and not _QCODE_RE.match(label):
                raise ValueError(
                    "simReady.semanticLabels"
                    f"[{index}].labels[{label_index}] must be a Wikidata QCode"
                )
            if label not in labels_by_taxonomy[taxonomy]:
                labels_by_taxonomy[taxonomy].append(label)

    legacy_class = params.get("semanticClass")
    if legacy_class is not None:
        if not isinstance(legacy_class, str):
            raise ValueError("simReady.semanticClass must be a string")
        legacy_label = legacy_class.strip()
        if legacy_label and legacy_label not in labels_by_taxonomy["class"]:
            labels_by_taxonomy["class"].append(legacy_label)

    return [
        {"taxonomy": taxonomy, "labels": labels_by_taxonomy[taxonomy]}
        for taxonomy in ("class", "wikidata_qcode")
        if labels_by_taxonomy[taxonomy]
    ]


def _apply_sim_ready(wrapper_prim: Usd.Prim, params: dict) -> None:
    """Apply UsdPhysics schemas to the wrapper and its descendant Mesh prims."""
    body_type = str(params.get("bodyType") or "dynamic").lower()
    stage = wrapper_prim.GetStage()

    if body_type in ("dynamic", "kinematic"):
        rb = UsdPhysics.RigidBodyAPI.Apply(wrapper_prim)
        rb.CreateRigidBodyEnabledAttr(True)
        rb.CreateKinematicEnabledAttr(body_type == "kinematic")

        mass_api = UsdPhysics.MassAPI.Apply(wrapper_prim)
        if params.get("mass") is not None:
            mass_api.CreateMassAttr(float(params["mass"]))
        elif params.get("density") is not None:
            mass_api.CreateDensityAttr(float(params["density"]))

    approximation = str(params.get("collisionApproximation") or "convexHull")
    mat_params = params.get("material") or {}
    material_path = _ensure_physics_material(stage, wrapper_prim, mat_params)
    material = UsdShade.Material(stage.GetPrimAtPath(material_path))

    mesh_count = 0
    for descendant in Usd.PrimRange(wrapper_prim):
        if descendant == wrapper_prim or not descendant.IsA(UsdGeom.Mesh):
            continue
        mesh_count += 1
        UsdPhysics.CollisionAPI.Apply(descendant).CreateCollisionEnabledAttr(True)
        UsdPhysics.MeshCollisionAPI.Apply(descendant).CreateApproximationAttr(
            approximation
        )
        UsdShade.MaterialBindingAPI(descendant).Bind(
            material,
            bindingStrength=UsdShade.Tokens.weakerThanDescendants,
            materialPurpose="physics",
        )

    if mesh_count == 0:
        _LOGGER.warning(
            "sim-ready: no Mesh prims under %s; skipped collider setup",
            wrapper_prim.GetPath(),
        )
    else:
        _LOGGER.info(
            "sim-ready: %s body + %d collider(s) on %s (approx=%s)",
            body_type,
            mesh_count,
            wrapper_prim.GetPath(),
            approximation,
        )

    semantic_labels = params.get("semanticLabels") or []
    if semantic_labels:
        _apply_semantic_labels(wrapper_prim, semantic_labels)


def _apply_semantic_labels(
    prim: Usd.Prim, semantic_labels: list[dict[str, list[str]]]
) -> None:
    """Apply modern SemanticsLabelsAPI labels plus legacy class fallback."""
    legacy_class = ""

    for entry in semantic_labels:
        taxonomy = entry["taxonomy"]
        labels = entry["labels"]
        if taxonomy == "class" and labels:
            legacy_class = legacy_class or labels[0]

        if UsdSemantics is None:
            if taxonomy != "class":
                _LOGGER.warning(
                    "sim-ready: UsdSemantics.LabelsAPI unavailable; "
                    "skipped semantic labels taxonomy '%s' on %s",
                    taxonomy,
                    prim.GetPath(),
                )
            continue

        try:
            labels_api = UsdSemantics.LabelsAPI.Apply(prim, taxonomy)
            labels_api.CreateLabelsAttr(labels)
            _LOGGER.info(
                "sim-ready: semantic labels %s=%s on %s",
                taxonomy,
                labels,
                prim.GetPath(),
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning(
                "sim-ready: failed to apply UsdSemantics.LabelsAPI taxonomy "
                "'%s' on %s",
                taxonomy,
                prim.GetPath(),
                exc_info=True,
            )

    if legacy_class:
        _apply_semantic_class(prim, legacy_class)


def _apply_semantic_class(prim: Usd.Prim, label: str) -> None:
    """Tag the prim with a UsdSemantics class label so that Replicator and
    other dataset tooling pick it up for ground-truth annotation."""
    sem = Semantics.SemanticsAPI.Apply(prim, "class")
    sem.CreateSemanticTypeAttr("class")
    sem.CreateSemanticDataAttr(label)
    _LOGGER.info("sim-ready: semantic class '%s' on %s", label, prim.GetPath())


def _ensure_physics_material(
    stage: Usd.Stage, parent_prim: Usd.Prim, mat_params: dict
) -> Sdf.Path:
    mat_path = parent_prim.GetPath().AppendPath("PhysicsMaterials/Default")
    if not stage.GetPrimAtPath(mat_path):
        material = UsdShade.Material.Define(stage, mat_path)
        api = UsdPhysics.MaterialAPI.Apply(material.GetPrim())
        api.CreateStaticFrictionAttr(float(mat_params.get("staticFriction", 0.5)))
        api.CreateDynamicFrictionAttr(float(mat_params.get("dynamicFriction", 0.5)))
        api.CreateRestitutionAttr(float(mat_params.get("restitution", 0.0)))
    return mat_path


def run(url: str, fmt: str, name: str = "", sim_ready: dict | None = None) -> str:
    return asyncio.get_event_loop().run_until_complete(
        import_asset_into_stage(url=url, fmt=fmt, name=name, sim_ready=sim_ready)
    )
