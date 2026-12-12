import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { brand } from '../config/brand';
import { assetTypes, inputFormats } from '../data/scenarios';

interface FormState {
  name: string;
  email: string;
  company: string;
  assetType: string;
  formats: string[];
  notes: string;
}

type Errors = Partial<Record<keyof FormState, string>>;

const PERSONAL_DOMAINS = ['gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'icloud.com', 'aol.com', 'proton.me', 'protonmail.com', 'live.com', 'rediffmail.com'];

function validate(f: FormState): Errors {
  const e: Errors = {};
  if (f.name.trim().length < 2) e.name = 'Enter your full name.';
  const email = f.email.trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) e.email = 'Enter a valid email address.';
  else if (PERSONAL_DOMAINS.includes(email.split('@')[1])) e.email = 'Please use your work email.';
  if (f.company.trim().length < 2) e.company = 'Enter your company.';
  if (!f.assetType) e.assetType = 'Select an asset type.';
  if (f.formats.length === 0) e.formats = 'Select at least one input format.';
  if (f.notes.length > 1500) e.notes = 'Keep notes under 1,500 characters.';
  return e;
}

const empty: FormState = { name: '', email: '', company: '', assetType: '', formats: [], notes: '' };

export default function PilotModal({
  open,
  preset,
  onClose,
}: {
  open: boolean;
  preset?: 'synthetic';
  onClose: () => void;
}) {
  const [form, setForm] = useState<FormState>(empty);
  const [errors, setErrors] = useState<Errors>({});
  const [status, setStatus] = useState<'idle' | 'sending' | 'sent' | 'mailto' | 'error'>('idle');
  const dialogRef = useRef<HTMLDivElement>(null);
  const firstRef = useRef<HTMLInputElement>(null);
  const lastFocus = useRef<HTMLElement | null>(null);
  const titleId = useId();
  const uid = useId();

  // open / reset
  useEffect(() => {
    if (!open) return;
    lastFocus.current = document.activeElement as HTMLElement;
    setStatus('idle');
    setErrors({});
    setForm({
      ...empty,
      assetType: assetTypes[0],
      formats: preset === 'synthetic' ? ['Use synthetic benchmark room'] : [],
    });
    document.body.style.overflow = 'hidden';
    const t = window.setTimeout(() => firstRef.current?.focus(), 30);
    return () => {
      window.clearTimeout(t);
      document.body.style.overflow = '';
      lastFocus.current?.focus?.();
    };
  }, [open, preset]);

  // escape + focus trap
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const els = dialogRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])',
        );
        if (!els.length) return;
        const first = els[0];
        const last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => {
    setForm((f) => ({ ...f, [k]: v }));
    if (errors[k]) setErrors((e) => ({ ...e, [k]: undefined }));
  };
  const toggleFormat = (fmt: string) =>
    set('formats', form.formats.includes(fmt) ? form.formats.filter((x) => x !== fmt) : [...form.formats, fmt]);

  const mailtoHref = () => {
    const body = [
      `Name: ${form.name}`,
      `Work email: ${form.email}`,
      `Company: ${form.company}`,
      `Asset type: ${form.assetType}`,
      `Input formats: ${form.formats.join(', ')}`,
      '',
      form.notes,
    ].join('\n');
    return `mailto:${brand.contactEmail}?subject=${encodeURIComponent(`Pilot audit request — ${form.company}`)}&body=${encodeURIComponent(body)}`;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const v = validate(form);
    setErrors(v);
    if (Object.keys(v).length) {
      const firstKey = Object.keys(v)[0];
      dialogRef.current?.querySelector<HTMLElement>(`[data-field="${firstKey}"]`)?.focus();
      return;
    }
    if (!brand.pilotEndpoint) {
      setStatus('mailto');
      window.location.href = mailtoHref();
      return;
    }
    try {
      setStatus('sending');
      const res = await fetch(brand.pilotEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...form, source: 'marketing-site', submittedAt: new Date().toISOString() }),
      });
      if (!res.ok) throw new Error(String(res.status));
      setStatus('sent');
    } catch {
      setStatus('error');
    }
  };

  const fieldErr = (k: keyof FormState) =>
    errors[k] ? (
      <p id={`${uid}-${k}-err`} className="mt-1.5 font-mono text-[10.5px] text-fail">
        {errors[k]}
      </p>
    ) : null;
  const aria = (k: keyof FormState) => ({
    'aria-invalid': !!errors[k],
    'aria-describedby': errors[k] ? `${uid}-${k}-err` : undefined,
    'data-field': k,
  });

  const done = status === 'sent' || status === 'mailto';

  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-6">
      <div className="absolute inset-0 bg-obsidian/80 backdrop-blur-sm" onClick={onClose} aria-hidden />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="panel ticks relative w-full sm:max-w-[640px] max-h-[92vh] overflow-y-auto bg-graphite"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between px-5 sm:px-7 h-12 border-b border-line-strong bg-graphite">
          <span className="font-mono text-[10.5px] uppercase tracking-wider text-dim">Pilot intake · 1-room mechanical</span>
          <button
            type="button"
            onClick={onClose}
            className="size-8 grid place-items-center text-slate hover:text-ink cursor-pointer"
            aria-label="Close"
          >
            <svg viewBox="0 0 16 16" className="size-4" fill="none" aria-hidden>
              <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.3" />
            </svg>
          </button>
        </div>

        {done ? (
          <div className="px-5 sm:px-7 py-10">
            <span className="inline-flex items-center gap-2 border border-pass/40 bg-pass/[0.08] px-2 h-6 font-mono text-[10.5px] text-pass">
              <span className="size-1.5 bg-current" aria-hidden /> REQUEST PREPARED
            </span>
            <h2 id={titleId} className="mt-5 text-[24px] font-semibold tracking-tight">
              {status === 'sent' ? 'Request received.' : 'Almost there — send the email.'}
            </h2>
            <p className="mt-3 text-[14.5px] leading-relaxed text-slate">
              {status === 'sent' ? (
                <>
                  We'll reply to <span className="text-ink">{form.email}</span> with a secure upload link and a short scoping call
                  for {form.assetType.toLowerCase()}.
                </>
              ) : (
                <>
                  Your email client should have opened with the request prefilled. If it didn't, send it to{' '}
                  <a className="text-ink underline decoration-line-strong underline-offset-4 hover:text-cad" href={mailtoHref()}>
                    {brand.contactEmail}
                  </a>
                  .
                </>
              )}
            </p>
            <dl className="mt-7 border border-line-strong divide-y divide-line font-mono text-[11.5px]">
              {[
                ['Company', form.company],
                ['Asset type', form.assetType],
                ['Inputs', form.formats.join(' · ')],
              ].map(([k, v]) => (
                <div key={k} className="grid grid-cols-[110px_1fr] gap-3 px-3 py-2">
                  <dt className="text-dim">{k}</dt>
                  <dd className="text-ink">{v}</dd>
                </div>
              ))}
            </dl>
            <button type="button" className="btn-secondary mt-8" onClick={onClose}>
              Close
            </button>
          </div>
        ) : (
          <form noValidate onSubmit={submit} className="px-5 sm:px-7 py-7">
            <h2 id={titleId} className="text-[24px] font-semibold tracking-tight">
              Request a pilot audit
            </h2>
            <p className="mt-2 text-[14px] leading-relaxed text-slate">
              Tell us about one mechanical room. We'll scope the pilot and send a secure upload link — no files are uploaded
              from this form.
            </p>

            <div className="mt-7 grid gap-5 sm:grid-cols-2">
              <div>
                <label htmlFor={`${uid}-name`} className="eyebrow block mb-2">
                  Name
                </label>
                <input
                  ref={firstRef}
                  id={`${uid}-name`}
                  className="field"
                  autoComplete="name"
                  value={form.name}
                  onChange={(e) => set('name', e.target.value)}
                  {...aria('name')}
                />
                {fieldErr('name')}
              </div>
              <div>
                <label htmlFor={`${uid}-email`} className="eyebrow block mb-2">
                  Work email
                </label>
                <input
                  id={`${uid}-email`}
                  type="email"
                  className="field"
                  autoComplete="email"
                  value={form.email}
                  onChange={(e) => set('email', e.target.value)}
                  {...aria('email')}
                />
                {fieldErr('email')}
              </div>
              <div>
                <label htmlFor={`${uid}-company`} className="eyebrow block mb-2">
                  Company
                </label>
                <input
                  id={`${uid}-company`}
                  className="field"
                  autoComplete="organization"
                  value={form.company}
                  onChange={(e) => set('company', e.target.value)}
                  {...aria('company')}
                />
                {fieldErr('company')}
              </div>
              <div>
                <label htmlFor={`${uid}-asset`} className="eyebrow block mb-2">
                  Asset type
                </label>
                <select
                  id={`${uid}-asset`}
                  className="field appearance-none bg-[length:10px] bg-no-repeat bg-[right_12px_center] pr-8"
                  style={{
                    backgroundImage:
                      "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%238A94A6' fill='none'/%3E%3C/svg%3E\")",
                  }}
                  value={form.assetType}
                  onChange={(e) => set('assetType', e.target.value)}
                  {...aria('assetType')}
                >
                  {assetTypes.map((a) => (
                    <option key={a} value={a} className="bg-graphite">
                      {a}
                    </option>
                  ))}
                </select>
                {fieldErr('assetType')}
              </div>
            </div>

            <fieldset className="mt-6" aria-describedby={errors.formats ? `${uid}-formats-err` : undefined}>
              <legend className="eyebrow mb-3">Input formats available</legend>
              <div className="grid gap-2 sm:grid-cols-2" data-field="formats" tabIndex={-1}>
                {inputFormats.map((fmt) => {
                  const on = form.formats.includes(fmt);
                  return (
                    <label
                      key={fmt}
                      className={`flex items-center gap-3 h-10 px-3 border cursor-pointer transition-colors text-[13px] ${
                        on ? 'border-cad/60 bg-cad/[0.06] text-ink' : 'border-line-strong text-slate hover:border-ink/25'
                      }`}
                    >
                      <input type="checkbox" className="accent-cad" checked={on} onChange={() => toggleFormat(fmt)} />
                      {fmt}
                    </label>
                  );
                })}
              </div>
              {fieldErr('formats')}
            </fieldset>

            <div className="mt-6">
              <label htmlFor={`${uid}-notes`} className="eyebrow block mb-2">
                Notes <span className="normal-case tracking-normal text-dim">(optional)</span>
              </label>
              <textarea
                id={`${uid}-notes`}
                rows={4}
                className="field h-auto py-2.5 resize-y"
                placeholder="Project stage, room size, design revision, scan accuracy, timeline…"
                value={form.notes}
                onChange={(e) => set('notes', e.target.value)}
                {...aria('notes')}
              />
              {fieldErr('notes')}
            </div>

            {status === 'error' && (
              <p className="mt-5 font-mono text-[11px] text-fail" role="alert">
                Couldn't submit right now. Please email{' '}
                <a href={mailtoHref()} className="underline">
                  {brand.contactEmail}
                </a>
                .
              </p>
            )}

            <div className="mt-8 flex flex-col-reverse sm:flex-row sm:items-center gap-4 sm:justify-between">
              <p className="font-mono text-[10.5px] text-dim">Used only to scope your pilot.</p>
              <button type="submit" className="btn-primary" disabled={status === 'sending'}>
                {status === 'sending' ? 'Sending…' : 'Submit pilot request'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
