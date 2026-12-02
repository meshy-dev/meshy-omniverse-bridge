# Meshy Bridge for NVIDIA Omniverse

Receive models generated in the [Meshy webapp](https://www.meshy.ai) directly into NVIDIA Omniverse and Isaac Sim. Same one-click "Send To" flow Meshy already offers for its other DCC integrations.

## How it works

The extension runs a small HTTP server on port `5331` (localhost only). From the [Meshy webapp](https://www.meshy.ai), click **Send to OV/Isaac** on any completed model. The asset arrives on your active stage with materials, orientation, and units sorted out automatically.

Isaac Sim users get a Sim-Ready dialog before sending where they can choose body type, optional mass or density overrides, collision approximation, real-world height, friction, semantic class, and optional Wikidata QCode. These are applied as `UsdPhysics` and modern `UsdSemantics` labels when the active Kit runtime supports them, with legacy class semantics preserved for older Isaac builds.

No API keys, no login inside Omniverse -- all auth stays in the webapp session.

## Usage

1. Open or create a stage in Kit (`File - New`).
2. On [meshy.ai](https://www.meshy.ai), open any completed model and click **Send to → OV/Isaac**.
3. (Optional) Fill in the Sim-Ready dialog for physics, height, and semantic labels.
4. The model lands on your stage. Hit Play in Isaac Sim to see physics in action.

## Configuration

The bridge listens on `127.0.0.1:5331` by default. Override the port via Kit launch args: `--/exts/ai.meshy.bridge/server/port=5331`. Send To on meshy.ai always targets port 5331, so use another port only for manual testing.

## Links

- [Source code and full API reference](https://github.com/meshy-dev/meshy-omniverse-bridge)
- [Meshy webapp](https://www.meshy.ai)
