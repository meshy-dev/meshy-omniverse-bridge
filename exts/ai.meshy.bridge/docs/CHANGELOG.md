# Changelog

## [0.1.0] — initial release

- Local HTTP bridge on `127.0.0.1:5331` with `/status` + `/import` and CORS support for the Meshy webapp.
- `POST /import` downloads a presigned `.usdz` (or `.glb` / `.fbx`), auto-converts non-USD inputs via `omni.kit.asset_converter`, and adds the asset as a reference under `/World/<slug>` on the active stage.
- Standard up-axis and unit handling applied at the wrapper Xform, so assets land correctly oriented and scaled regardless of how the source layer was authored.
- Optional `simReady` payload carries Sim-Ready properties from the Meshy webapp dialog. Physics: `UsdPhysics.RigidBodyAPI` + `MassAPI` on the wrapper and `UsdPhysics.CollisionAPI` + `MeshCollisionAPI` + a bound physics material on every descendant `Mesh`. Real-world height: `heightMeters` overrides the default unit scaling so the imported asset's world bounding-box Z extent equals the requested value. Semantic labels are authored through modern `UsdSemantics.LabelsAPI` when available, with `semanticClass` kept as a legacy class fallback for Replicator and other dataset tooling.
- `bodyType: "static"` applies colliders only; `bodyType: "dynamic"` rejects triangle mesh collision modes (`none` and `meshSimplification`).
- Sim-Ready mass defaults to Auto. The bridge authors `mass` or `density` only when explicitly provided.
