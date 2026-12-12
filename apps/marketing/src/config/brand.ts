/**
 * Single source of truth for brand identity.
 * Rename the company by editing this file only — the page title, meta tags,
 * nav wordmark, footer, JSON-LD and pilot intake all read from here.
 */
export const brand = {
  /** Wordmark shown in the nav and footer (uppercase reads best). */
  name: 'DATUMGRID',
  /** Legal / sentence-case name used in prose and metadata. */
  legalName: 'Datumgrid',
  tagline: 'Spatial Verification Infrastructure for the Built World',
  /** Bare domain, no protocol. Used for canonical URL and OG tags. */
  domain: 'datumgrid.example',
  contactEmail: 'pilots@datumgrid.example',
  /**
   * Optional HTTPS endpoint that accepts the pilot intake form as JSON (POST).
   * Leave empty to fall back to a prefilled email to `contactEmail`.
   */
  pilotEndpoint: '',
  /** Short meta description for search and link previews (<160 chars). */
  description:
    'Compare engineering designs, contractor quantities, and installed physical assets to catch costly discrepancies before handover.',
} as const;

export type Brand = typeof brand;

export const siteUrl = `https://${brand.domain}`;
