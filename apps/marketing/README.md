# `apps/marketing` — public company website

Standalone Vite + React + TypeScript + Tailwind CSS v4 site for the spatial verification platform.
It is independent of `apps/web/` (the Three.js engineering application) and shares no code with it.

## Run locally

```bash
cd apps/marketing
npm install
npm run dev        # http://localhost:5173
npm run build      # type-check + production build → dist/
npm run preview    # serve the built dist/ locally
```

Requires Node 18.18+ (tested on Node 22). `dist/` is a static site: deploy it to any static host
(Cloudflare Pages, Vercel, Netlify, S3 + CloudFront).

## Rename the company in one edit

Everything brand-related lives in **`src/config/brand.ts`**: wordmark, legal name, tagline, domain,
contact email, meta description and the optional pilot-form endpoint. The page title, Open Graph /
Twitter tags, canonical URL and JSON-LD in `index.html` are filled from that file at build time
(see the `brandHtml` plugin in `vite.config.ts`).

The one exception is `public/og.png` (the social preview image), which is a screenshot of the hero.
Re-capture it after a rename.

## Pilot intake form

`src/components/PilotModal.tsx` validates client-side (name, work email — personal domains rejected,
company, asset type, at least one input format, notes ≤ 1,500 chars).

- `brand.pilotEndpoint` **empty** (default): on submit it opens a prefilled email to `brand.contactEmail`.
- `brand.pilotEndpoint` **set**: it POSTs the form as JSON and shows a confirmation, falling back to
  email on error.

## Where things live

| Path | What |
|---|---|
| `src/config/brand.ts` | Brand identity (single source of truth) |
| `src/data/scenarios.ts` | Every figure on the site — all illustrative verification scenarios |
| `src/lib/metrology.ts` | 3-state decision rule (`uncertainty_mm` vs `allowed_tolerance_mm`) |
| `src/components/HeroScene.tsx` | Procedural Three.js mechanical room: design / as-built / audit layers |
| `src/components/VerificationInspector.tsx` | Tabbed inspector; panels in `src/components/inspector/` (Modes A–D) |
| `src/components/ArchitectureDiagram.tsx` | Interactive SVG of the 3-graph architecture |
| `src/components/PilotModal.tsx` | Intake modal with validation and confirmation state |

## Content rules (keep these when editing copy)

- No accuracy absolutes ("100%", "zero hallucinations"). Talk about reproducible geometry, traceable
  evidence and explicit uncertainty.
- No ML model names in the hero or value props; technical depth belongs in the Architecture section.
- No customer logos, testimonials or traction numbers. Engineering figures are labelled as
  illustrative verification scenarios.
- Accent colours are functional only: emerald = PASS, amber = REVIEW, red = FAIL, cyan = design/CAD.

## Notes

- No runtime network fetches: fonts are bundled via `@fontsource`, and the 3D scene is generated in
  code (no model or texture downloads). Three.js is code-split and lazy-loaded with the hero canvas.
- The 3D canvas pauses rendering when off-screen, respects `prefers-reduced-motion`, and disables
  orbit controls on touch devices so the page still scrolls.
- As-built offsets in the hero are drawn ×10 so millimetre deviations are visible at room scale;
  the canvas says so on screen.
