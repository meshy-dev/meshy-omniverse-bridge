# Meshy Omniverse Bridge

An NVIDIA Omniverse / Isaac Sim Kit extension that lets users send
Meshy-generated 3D models from the [Meshy webapp](https://www.meshy.ai) directly
into the active USD stage with one click — plus a Sim-Ready physics dialog for
Isaac Sim users who want collisions, mass/density overrides, semantics, and
friction wired up at import time.

---

## For Users

### Requirements

- A [Meshy](https://www.meshy.ai) account
- One of:
  - **Isaac Sim 6.0+** (pip-install or Launcher)
  - **Omniverse Kit-based app** (USD Composer, USD Explorer, Code, …)

### Download

Grab the latest extension zip from the [Releases](../../releases) page:

| File | Notes |
|------|-------|
| `meshy-omniverse-bridge-v<version>.zip` | Drop into Kit's Extension Manager |

### Usage

1. **Install the extension**

   In Kit: `Window → Extensions → ☰ → Settings → Extension Search Paths`,
   add the unzipped folder's `exts/` directory.

   Alternatively: `☰ → Import Selection` and pick the zip.

2. **Enable**

   Search **Meshy Bridge** in the Extensions panel → toggle **Enable**
   and **Autoload**.

3. **Open a stage**

   `File → New` (or load an existing scene). The bridge writes into the
   active stage — without one, imports fail with a clear error.

4. **Send a model from Meshy**

   On [meshy.ai](https://www.meshy.ai), open any completed model →
   toolbar **Plugin** button → **Send to OV/Isaac**.

   - Isaac Sim users see a **Sim-Ready Physics** dialog first (body type,
     optional mass/density override, collision, semantic labels, friction).
   - The model lands at `/World/<slug>` with materials, axis correction,
     and (optionally) UsdPhysics schemas applied.

5. **Play simulation** (Isaac Sim)

   Hit `▶` in the toolbar. Dynamic bodies fall, static colliders stay put,
   and physics material values drive friction / bounce.

> **Note:** Keep Kit running while using Meshy. The bridge listens only
> while the extension is enabled.

---

## For Developers

### Architecture

```
Meshy Webapp (browser)
    │
    │  HTTP  127.0.0.1:5331
    │  POST /import  { url, format, name, simReady? }
    │
Meshy Omniverse Bridge (Kit extension, aiohttp server)
    │
    │  download → tempfile
    │  asset_converter (if not USD)
    │  AddReference + axis/unit fix
    │  UsdPhysics schemas (if simReady)
    │
Active USD Stage
```

The extension follows the same `/status` + `/import` Send-To contract as
Meshy's other DCC bridges (Blender, Unity, Unreal, Maya, 3DS Max, Godot),
so the webapp side wires up the OV/Isaac tile with the same code path as
the others. Bridge listens on `port: 5331`, accepts `format: "usdz"`.

### API Endpoints

| Method | Path      | Body |
|--------|-----------|------|
| GET    | `/status` | — |
| POST   | `/import` | see below |
| OPTIONS| `/status`, `/import` | CORS preflight |

`/status` →

```json
{ "status": "ok", "dcc": "omniverse", "version": "0.1.0" }
```

`/import` request body:

```json
{
  "url": "<presigned usdz / glb / fbx URL>",
  "format": "usdz",
  "name": "optional-slug",
  "simReady": {
    "bodyType": "dynamic",
    "collisionApproximation": "convexHull",
    "material": {
      "staticFriction": 0.5,
      "dynamicFriction": 0.5,
      "restitution": 0.0
    },
    "heightMeters": 1.2,
    "semanticLabels": [
      { "taxonomy": "class", "labels": ["chair"] },
      { "taxonomy": "wikidata_qcode", "labels": ["Q15026"] }
    ],
    "semanticClass": "chair"
  }
}
```

`/import` response (success):

```json
{ "status": "ok", "prim": "/World/Meshy_a1b2c3d4" }
```

The `simReady` field is optional. When omitted, the extension behaves as
a pure file-transfer bridge. When present, it must be a JSON object.
Invalid Sim-Ready parameters are rejected with `400`.

### Sim-Ready payload schema

| Field | Type | Default | Notes |
|-------|------|---------|-------|
| `bodyType` | `"dynamic" \| "kinematic" \| "static"` | `dynamic` | `static` skips RigidBody/Mass; colliders only |
| `mass` | positive float (kg) | — | Optional explicit mass. If omitted together with `density`, the bridge does not author either MassAPI value. |
| `density` | positive float (kg/m³) | — | Optional explicit density. Used only when `mass` is omitted. |
| `collisionApproximation` | enum | `convexHull` | `convexHull`, `convexDecomposition`, `meshSimplification`, `boundingCube`, `boundingSphere`, `none`. Dynamic bodies reject `meshSimplification` and `none`. |
| `material.staticFriction` | float (0..1) | `0.5` | |
| `material.dynamicFriction` | float (0..1) | `0.5` | |
| `material.restitution` | float (0..1) | `0.0` | |
| `heightMeters` | float (m) | — | Real-world height. When set, replaces the default `metersPerUnit` scaling so the post-import bounding-box Z extent equals this value. |
| `semanticLabels` | array | — | Modern semantic labels, each `{ "taxonomy": "class" \| "wikidata_qcode", "labels": string[] }`. QCode labels must match `^Q[1-9][0-9]*$`. |
| `semanticClass` | string | — | Legacy compatibility field. Merged into `semanticLabels` as taxonomy `class` and also authored through legacy `SemanticsAPI("class")`. |

Schema mapping on the active stage:

- `UsdPhysics.RigidBodyAPI` + `MassAPI` on the wrapper Xform for `dynamic`
  and `kinematic` bodies. Auto mass mode means neither `mass` nor `density`
  is authored.
- `UsdPhysics.CollisionAPI` + `MeshCollisionAPI` on every descendant
  `UsdGeomMesh`.
- A `UsdShade.Material` with `PhysicsMaterialAPI` at
  `<wrapper>/PhysicsMaterials/Default`, bound on every collider via the
  `"physics"` material purpose (does not affect visual material).
- `UsdSemantics.LabelsAPI` on the wrapper when the active Kit runtime exposes
  the API. The class label is also authored through legacy
  `SemanticsAPI("class")`; if the modern API is unavailable, `wikidata_qcode`
  labels are skipped with a warning instead of failing the import.

### Settings

Set in `extension.toml` or override via Kit launch args
(`--/exts/ai.meshy.bridge/server/port=5331`):

| Key | Default | Description |
|-----|---------|-------------|
| `exts."ai.meshy.bridge".server.host` | `127.0.0.1` | Bind address |
| `exts."ai.meshy.bridge".server.port` | `5331` | Must match webapp `DCC_LIST.omniverse.port` |

### Local Development

```bash
# 1. Clone
git clone git@github.com:meshy-dev/meshy-omniverse-bridge.git
cd meshy-omniverse-bridge

# 2. Point Kit at the local exts/ folder
#    Window → Extensions → ☰ → Settings → Extension Search Paths
#    add: <repo-root>/exts
#
# 3. Enable "Meshy Bridge" and toggle Autoload.
# 4. Restart Kit or use the Extension Manager's Reload to pick up code changes.
```

Smoke test without the webapp:

```bash
curl http://127.0.0.1:5331/status

curl -X POST http://127.0.0.1:5331/import \
  -H 'Content-Type: application/json' \
  -d '{"url":"<usdz URL>","format":"usdz","name":"TestBox","simReady":{"bodyType":"dynamic","collisionApproximation":"convexHull","semanticLabels":[{"taxonomy":"class","labels":["chair"]},{"taxonomy":"wikidata_qcode","labels":["Q15026"]}],"material":{"staticFriction":0.6,"dynamicFriction":0.4,"restitution":0.3}}}'
```

### Project Structure

```
meshy-omniverse-bridge/
├── README.md                         # this file
├── LICENSE                           # MIT
└── exts/
    └── ai.meshy.bridge/
        ├── config/extension.toml     # Kit metadata + settings
        ├── ai/meshy/bridge/
        │   ├── __init__.py
        │   ├── extension.py          # on_startup / on_shutdown lifecycle
        │   ├── server.py             # aiohttp /status + /import + CORS
        │   └── importer.py           # download → USD → AddReference → UsdPhysics
        └── docs/
            ├── README.md             # Extensions-panel doc
            └── CHANGELOG.md
```

### Webapp Contract — keep in sync

The bridge port + payload schema is hard-coded webapp-side in:

- `features/task/config/dcc.tsx` — `DCC_LIST` entry + `useDCCList`
- `features/task/api/send-to-dcc.tsx` — `sendUrlToDCC` (action-menu path)
- `components/workspace/Toolbar/ModelDownloader/DCCBridgeButton.tsx` —
  `sendModelUrlToDCC` (toolbar popover path)
- `components/workspace-v2/Viewport/Toolbar/hooks/usePluginPopover.tsx` —
  intercepts OV clicks to open the Sim-Ready dialog
- `features/task/sim-ready/` — dialog component, zustand store, types
- `next.config.ts` — `connect-src` must include `http://localhost:5331`

Changing `port`, `format`, the `/import` payload schema, or the
`simReady` shape requires updating both repos in the same PR.

### Notes

- The bridge binds to `127.0.0.1` only and uses `Access-Control-Allow-Origin: *`
  to accept the webapp's cross-origin call.
- The incoming USD layer must have `defaultPrim` set. Layers without it
  are rejected with a clear error message.

## License

MIT — see [`LICENSE`](LICENSE).
