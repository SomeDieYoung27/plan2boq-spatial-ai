/**
 * Illustrative verification scenarios.
 * Every figure on the site comes from this file. None of them are customer results:
 * they mirror the hand-checked synthetic mechanical room in the engineering roadmap.
 */

export const ILLUSTRATIVE_NOTE = 'Illustrative verification scenario — not customer data';

/* ───────────────────────── Hero scene ───────────────────────── */

export const heroScene = {
  frame: 'SITE_GRID_01',
  scan: 'SCAN-T1-0042',
  designRev: 'REV-C',
  /** Visual exaggeration applied to as-built offsets so mm deviations read at room scale. */
  displayScale: 10,
  findings: [
    {
      id: 'CHW-S-04',
      label: 'CHW supply header · DN300',
      deviationMm: 24,
      uncertaintyMm: 3,
      toleranceMm: 15,
      rule: 'RULE-MEP-014',
      verdict: 'FAIL' as const,
    },
    {
      id: 'CHW-R-02',
      label: 'CHW return header · DN300',
      deviationMm: 18,
      uncertaintyMm: 5,
      toleranceMm: 15,
      rule: 'RULE-MEP-014',
      verdict: 'REVIEW' as const,
    },
  ],
};

/* ──────────────────── Mode B — cross-sheet & BOQ ──────────────────── */

export const modeB = {
  rule: 'RULE-QTY-003',
  asset: {
    id: 'CHW-S-12',
    description: 'Chilled-water supply, DN150 carbon steel, grid C-4 → C-6',
    designLengthM: 10.0,
  },
  sheets: [
    {
      ref: 'M-101',
      rev: 'REV-C',
      title: 'Mechanical Room — Piping Plan L1',
      status: 'active' as const,
      note: 'Plan view, grid C-4 → C-6',
    },
    {
      ref: 'M-104',
      rev: 'REV-B',
      title: 'Chiller Plant — Enlarged Plan',
      status: 'active' as const,
      note: 'Enlarged view of same run (detail 2)',
    },
    {
      ref: 'M-101',
      rev: 'REV-B',
      title: 'Mechanical Room — Piping Plan L1',
      status: 'superseded' as const,
      note: 'Superseded 2026-10-18 — kept for audit trail',
    },
  ],
  boq: {
    item: 'BOQ 3.2.14',
    description: 'Supply & install DN150 CS chilled-water pipe',
    submittedM: 20.0,
    verifiedUniqueM: 10.0,
  },
};

/* ──────────────────── Mode C — design vs as-built ──────────────────── */

export interface ToleranceRow {
  id: string;
  element: string;
  observedMm: number | null;
  uncertaintyMm: number | null;
  evidence: string;
  note?: string;
}

export const modeC = {
  rule: 'RULE-MEP-014',
  ruleText: 'Allowed lateral offset from design centreline',
  defaultToleranceMm: 15,
  minToleranceMm: 10,
  maxToleranceMm: 30,
  axisMaxMm: 35,
  rows: [
    {
      id: 'CHW-S-01',
      element: 'Supply branch · DN200',
      observedMm: 8,
      uncertaintyMm: 2,
      evidence: 'SCAN-T1-0042 · bbox 14',
    },
    {
      id: 'CHW-R-02',
      element: 'Return header · DN300',
      observedMm: 18,
      uncertaintyMm: 5,
      evidence: 'SCAN-T1-0042 · bbox 22',
    },
    {
      id: 'CHW-S-04',
      element: 'Supply header · DN300',
      observedMm: 24,
      uncertaintyMm: 3,
      evidence: 'SCAN-T1-0042 · bbox 31',
    },
    {
      id: 'CHW-V-09',
      element: 'Butterfly valve · DN300',
      observedMm: null,
      uncertaintyMm: null,
      evidence: 'SCAN-T1-0042 · bbox 37',
      note: 'Occluded by AHU-02 · 11% surface coverage',
    },
  ] satisfies ToleranceRow[],
};

/* ──────────────────── Mode A — code & clearance ──────────────────── */

export interface ClearanceCheck {
  id: string;
  rule: string;
  subject: string;
  obstruction: string;
  requiredMm: number;
  observedMm: number;
  uncertaintyMm: number;
  coord: { x: number; y: number; z: number };
  basis: string;
}

export const modeA = {
  room: 'ELEC-RM-02 · 11 kV / LV switch room',
  checks: [
    {
      id: 'CLR-01',
      rule: 'RULE-ELE-007',
      subject: 'SWG-02 front working space',
      obstruction: 'CHW-R-02 support column SC-14',
      requiredMm: 1200,
      observedMm: 940,
      uncertaintyMm: 6,
      coord: { x: 14212, y: 3880, z: 0 },
      basis: 'Project electrical spec §4.2 (illustrative)',
    },
    {
      id: 'CLR-02',
      rule: 'RULE-ELE-011',
      subject: 'TX-01 side access clearance',
      obstruction: 'Cable tray riser CT-05',
      requiredMm: 1000,
      observedMm: 985,
      uncertaintyMm: 20,
      coord: { x: 18640, y: 6105, z: 0 },
      basis: 'Project electrical spec §4.5 (illustrative)',
    },
    {
      id: 'CLR-03',
      rule: 'RULE-MEP-022',
      subject: 'CHW-R-02 to cable tray CT-05 vertical separation',
      obstruction: 'Crossing at grid E-3',
      requiredMm: 300,
      observedMm: 340,
      uncertaintyMm: 6,
      coord: { x: 16020, y: 5410, z: 2850 },
      basis: 'Project MEP coordination spec §2.3 (illustrative)',
    },
  ] satisfies ClearanceCheck[],
};

/* ──────────────────── Mode D — temporal drift ──────────────────── */

export const modeD = {
  t1: { label: 'T1 · Handover', date: '2026-03-02', scan: 'SCAN-T1-0042' },
  t2: { label: 'T2 · Month 6', date: '2026-09-01', scan: 'SCAN-T2-0187' },
  findings: [
    {
      id: 'DRF-01',
      rule: 'RULE-OM-031',
      subject: 'CHW-S-04 mid-span deflection, supports PS-07 → PS-08 (6.0 m span)',
      t1: '2 mm ± 2 mm',
      t2: '13 mm ± 2 mm',
      limit: 'Δ ≤ 8 mm vs T1',
      deltaMm: 11,
      uncertaintyMm: 2,
      limitMm: 8,
    },
    {
      id: 'DRF-02',
      rule: 'RULE-OM-040',
      subject: 'Maintenance corridor clear width, grid B-2 → B-5',
      t1: '1,210 mm ± 10 mm',
      t2: '610 mm ± 10 mm',
      limit: '≥ 900 mm clear',
      deltaMm: null,
      uncertaintyMm: 10,
      limitMm: 900,
    },
  ],
  route: [
    { id: 'WP-01', label: 'Corridor B-2', action: 'Capture' },
    { id: 'WP-02', label: 'Pump bay P-01/P-02', action: 'Capture' },
    { id: 'WP-03', label: 'Header span PS-07 → PS-08', action: 'Capture' },
    { id: 'WP-04', label: 'Wall penetration WP-03', action: 'Capture' },
    { id: 'WP-05', label: 'Valve CHW-V-09 (rescan)', action: 'Targeted rescan' },
  ],
};

/* ──────────────────── Content blocks ──────────────────── */

export const costlyGap = [
  {
    flow: 'Flow 2',
    phase: 'Detailed engineering & BOQ',
    title: 'Conflicting drawings & double-counted BOQs',
    body: 'Duplicate floor plans, superseded revisions, and plan-vs-schedule diameter mismatches silently inflate contractor claims.',
    signals: ['Duplicate views across sheets', 'Superseded revisions in takeoff', 'Plan ≠ schedule DN'],
  },
  {
    flow: 'Flow 3',
    phase: 'Construction as-built QA',
    title: 'Unverified field installations',
    body: 'Millimetre and centimetre pipe, sleeve, and switchgear offsets go unnoticed until commissioning clashes force costly rework.',
    signals: ['Centreline offsets', 'Sleeve / penetration misalignment', 'Clearance encroachment'],
  },
  {
    flow: 'Flow 4',
    phase: 'Operations & maintenance',
    title: 'No continuous as-built truth',
    body: 'Static handover drawings go stale on day one. O&M teams lack temporal drift tracking across critical mechanical and electrical assets.',
    signals: ['Support sag over time', 'Corridor obstructions', 'Undocumented field changes'],
  },
];

export const modes = [
  {
    key: 'B',
    tab: 0,
    name: 'Cross-Sheet & BOQ Reconciliation',
    short: 'Drawings ↔ schedules ↔ contractor quantities',
    body: 'Resolves every quantity to a single physical asset, so duplicate views and superseded revisions cannot inflate a claim.',
  },
  {
    key: 'C',
    tab: 1,
    name: 'Design vs. As-Built Tolerance',
    short: 'IFC / CAD ↔ registered LiDAR',
    body: 'Measures installed position against design with explicit uncertainty, and returns Pass, Review, or Fail — never a guess.',
  },
  {
    key: 'A',
    tab: 2,
    name: 'Code & Clearance Audit',
    short: 'Rules ↔ 3D geometry',
    body: 'Checks working space, setbacks, and MEP separations on real geometry, with the rule ID and coordinates attached.',
  },
  {
    key: 'D',
    tab: 3,
    name: 'Temporal Drift & O&M',
    short: 'Scan T1 ↔ scan T2',
    body: 'Compares repeat captures against the handover baseline to flag sag, movement, and obstructions as they develop.',
  },
] as const;

export const pillars = [
  {
    title: 'Hybrid 2D ingestion',
    body: 'Exact vector CAD geometry is preserved intact. ML perception is used only where vectors do not exist: raster scans, dense P&ID / MEP symbols, and schedules — and every model is benchmarked against a classical extraction baseline.',
    spec: ['PDF · DWG · DXF · IFC4', 'Vector snapping + scale calibration', 'Raster → symbols, schedules, legends'],
  },
  {
    title: 'Three capture accuracy tiers',
    body: 'Capture method decides what a measurement may be used for. Ordinary video never produces a millimetre verdict.',
    spec: [
      'Tier 1 · Visual RGB — asset discovery',
      'Tier 2 · Calibrated RGB — dimensional screening',
      'Tier 3 · Survey-controlled LiDAR — tolerance-grade review',
    ],
  },
  {
    title: 'Open engineering standards',
    body: 'Results leave the platform in formats your teams already audit: no proprietary lock-in, every row traceable to its source.',
    spec: ['Native IFC4 ingestion & export', 'Excel measurement sheets', 'Annotated DXF / PDF redlines', 'API / ERP integration'],
  },
];

export const industries = [
  {
    name: 'Data Centers',
    status: 'Active pilot focus',
    active: true,
    body: 'Chilled-water mechanical rooms first: pipe runs, elbows, valves, pumps, equipment envelopes, and slab / wall penetrations.',
    assets: ['CHW piping', 'Pumps & valves', 'Penetrations', 'Equipment envelopes'],
  },
  {
    name: 'Grid Substations & BESS',
    status: 'Next expansion',
    active: false,
    body: 'Switchgear and transformer working space, cable tray routing, container spacing, and earthing quantities.',
    assets: ['Switchgear', 'Transformers', 'Cable trays', 'BESS containers'],
  },
  {
    name: 'Industrial & Process EPCs',
    status: 'Expansion',
    active: false,
    body: 'Pipe racks, P&ID-to-isometric consistency, equipment nozzle positions, and steel quantity reconciliation.',
    assets: ['Pipe racks', 'P&ID ↔ ISO', 'Structural steel', 'Nozzles'],
  },
  {
    name: 'Renewable & Megaprojects',
    status: 'Expansion',
    active: false,
    body: 'Highly repeated layouts where small per-unit quantity errors compound into large claim differences.',
    assets: ['Repeated arrays', 'BOQ at scale', 'Progress certification', 'Temporal QA'],
  },
];

export const assetTypes = [
  'Data center — mechanical room',
  'Data center — electrical room',
  'Grid substation',
  'BESS facility',
  'Industrial / process EPC',
  'Renewable / megaproject',
  'Other',
] as const;

export const inputFormats = [
  'IFC4',
  'DWG / DXF',
  'PDF drawings',
  'BOQ (XLSX / CSV)',
  'LiDAR (E57 / LAS)',
  'RGB walkthrough video',
  'Use synthetic benchmark room',
] as const;
