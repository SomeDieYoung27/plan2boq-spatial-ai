# Spatial Evidence Viewer (`apps/web`)

React + TypeScript + Three.js engineering workbench for `plan2boq-spatial-ai`.

## Run Locally

1. Start the FastAPI backend (from repo root):
   ```powershell
   uv run uvicorn spatial_api.app:app --reload --port 8000
   ```
2. Start the Three.js Spatial Evidence Viewer:
   ```powershell
   cd apps/web
   npm install
   npm run dev
   ```
3. Open `http://localhost:5173`.
   * Click **Mechanical Room Demo** (loads Modes A/B/C + 3D LiDAR cloud + switchgear clearance clash).
   * Click **Upload IFC4** to ingest and audit any real `.ifc` file directly in the browser.
   * Drag the **Allowed Pipe Lateral Tolerance** slider (`5–30 mm`) to watch 3-state metrology verdicts (`PASS / REVIEW / FAIL`) update live.
   * Click **Export Audit + BOM (.xlsx)** for the 4-sheet pure-Python Excel workbook.
