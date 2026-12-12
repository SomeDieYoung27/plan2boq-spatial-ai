/**
 * 3-state metrology decision rule.
 * Engineering tolerance (allowed_tolerance_mm, on the rule) is kept separate from
 * measurement uncertainty (uncertainty_mm, on the evidence). The verdict depends on
 * where the interval [observed − u, observed + u] sits relative to the limit.
 *
 *   upper ≤ limit          → PASS     (whole interval within tolerance, limit inclusive)
 *   lower > limit          → FAIL     (whole interval outside tolerance)
 *   otherwise              → REVIEW   (interval crosses the limit: inconclusive)
 *   no valid measurement   → RESCAN   (never reported as missing or complete)
 */
export type Verdict = 'PASS' | 'REVIEW' | 'FAIL' | 'RESCAN';

export interface Interval {
  lower: number;
  upper: number;
}

export function interval(observedMm: number, uncertaintyMm: number): Interval {
  return { lower: Math.max(0, observedMm - uncertaintyMm), upper: observedMm + uncertaintyMm };
}

export function decide(
  observedMm: number | null,
  uncertaintyMm: number | null,
  allowedToleranceMm: number,
): Verdict {
  if (observedMm === null || uncertaintyMm === null) return 'RESCAN';
  const { lower, upper } = interval(observedMm, uncertaintyMm);
  if (upper <= allowedToleranceMm) return 'PASS';
  if (lower > allowedToleranceMm) return 'FAIL';
  return 'REVIEW';
}

/** Minimum-clearance variant: the observed value must be at least the required value. */
export function decideMinimum(observedMm: number, uncertaintyMm: number, requiredMm: number): Verdict {
  const { lower, upper } = interval(observedMm, uncertaintyMm);
  if (lower >= requiredMm) return 'PASS';
  if (upper < requiredMm) return 'FAIL';
  return 'REVIEW';
}

export const verdictLabel: Record<Verdict, string> = {
  PASS: 'PASS',
  REVIEW: 'REVIEW / INCONCLUSIVE',
  FAIL: 'FAIL',
  RESCAN: 'RESCAN REQUIRED',
};

export const verdictColor: Record<Verdict, string> = {
  PASS: '#10B981',
  REVIEW: '#F59E0B',
  FAIL: '#EF4444',
  RESCAN: '#8A94A6',
};

/** Format millimetres with thousands separators: 2424 → "2,424". */
export function mm(value: number, digits = 0): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
