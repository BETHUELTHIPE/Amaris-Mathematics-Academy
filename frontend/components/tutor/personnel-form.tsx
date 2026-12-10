"use client";

import { useId, useRef, useState, type FocusEvent, type FormEvent } from "react";
import { useFormStatus } from "react-dom";
import {
  personnelErrors, personnelToday, type PersonnelErrors, type PersonnelField, type PersonnelKind,
} from "@/lib/tutor-personnel-validation";

const fieldClass = "min-h-11 min-w-0 rounded-lg border border-slate-300 p-3 aria-invalid:border-[#b12b2b]";

function Submit() {
  const { pending } = useFormStatus();
  return <button type="submit" disabled={pending} className="min-h-11 rounded-xl bg-[#0b2a5b] px-4 font-semibold text-white disabled:opacity-60">
    {pending ? "Submitting…" : "Submit confirmed form"}
  </button>;
}

export function TutorPersonnelForm({ kind, recordId, version, action }: {
  kind: PersonnelKind;
  recordId: string;
  version?: string;
  action: (form: FormData) => Promise<void>;
}) {
  const id = useId();
  const [touched, setTouched] = useState<Partial<Record<PersonnelField, boolean>>>({});
  const [errors, setErrors] = useState<PersonnelErrors>({});
  const [attempted, setAttempted] = useState(false);
  const submitPointerDown = useRef(false);
  const isContract = kind === "contract";
  const isLeave = kind === "leave";

  function mark(field: PersonnelField, event: FocusEvent<HTMLInputElement | HTMLTextAreaElement>) {
    const form = event.currentTarget.form;
    if (!form) return;
    // A hint inserted above a pressed button can move it out from under the
    // pointer before click. Submission validates all fields in one pass.
    if (submitPointerDown.current || (event.relatedTarget instanceof HTMLButtonElement &&
        event.relatedTarget.form === form && event.relatedTarget.type === "submit")) return;
    setTouched(previous => ({ ...previous, [field]: true }));
    setErrors(personnelErrors(kind, new FormData(form)));
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    submitPointerDown.current = false;
    const next = personnelErrors(kind, new FormData(event.currentTarget));
    setErrors(next);
    const first = Object.keys(next)[0];
    if (!first) return;
    event.preventDefault();
    setAttempted(true);
    const field = event.currentTarget.elements.namedItem(first);
    if (field instanceof HTMLElement) requestAnimationFrame(() => field.focus());
  }

  function shown(field: PersonnelField) {
    return attempted || touched[field] ? errors[field] : undefined;
  }

  function attributes(field: PersonnelField) {
    const issue = shown(field);
    return {
      id: `${id}-${field}`,
      name: field,
      required: true,
      "aria-invalid": !!issue,
      "aria-describedby": issue ? `${id}-${field}-error` : undefined,
    };
  }

  function message(field: PersonnelField) {
    const issue = shown(field);
    return issue ? <span id={`${id}-${field}-error`} role={attempted ? undefined : "status"} className="text-sm font-medium text-[#9b2525]">{issue}</span> : null;
  }

  return <form action={action} noValidate onSubmit={submit}
    onPointerDownCapture={event => {
      submitPointerDown.current = event.target instanceof Element && !!event.target.closest('button[type="submit"]');
    }}
    onPointerUpCapture={() => { submitPointerDown.current = false; }}
    onPointerCancel={() => { submitPointerDown.current = false; }}
    onChange={event => setErrors(personnelErrors(kind, new FormData(event.currentTarget)))}
    className={`grid min-w-0 gap-4 ${isContract ? "" : "rounded-2xl border bg-white p-5"}`}>
    {!isContract && <h2 className="text-xl font-semibold">{isLeave ? "Leave request" : "Resignation notice"}</h2>}
    <input type="hidden" name="kind" value={kind} />
    <input type="hidden" name="id" value={recordId} />
    {isContract && <input type="hidden" name="version" value={version ?? ""} />}
    <p className="text-sm text-[#455775]">All fields are required. Type your full name to sign.</p>
    {attempted && Object.keys(errors).length > 0 && <div role="alert" className="rounded-lg border border-[#f0b4b4] bg-[#fff5f5] p-3 text-sm text-[#9b2525]">
      <p className="font-semibold">Please complete the highlighted fields before submitting:</p>
      <ul className="mt-1 list-disc pl-5">{Object.entries(errors).map(([key, text]) => <li key={key}>{text}</li>)}</ul>
    </div>}
    {!isContract && <>
      <div className="grid gap-1">
        <label htmlFor={`${id}-start_date`}>{isLeave ? "Start date" : "Requested effective date"}</label>
        <input {...attributes("start_date")} type="date" min={personnelToday()} className={fieldClass} onBlur={e => mark("start_date", e)} />
        {message("start_date")}
      </div>
      {isLeave && <div className="grid gap-1">
        <label htmlFor={`${id}-end_date`}>End date</label>
        <input {...attributes("end_date")} type="date" min={personnelToday()} className={fieldClass} onBlur={e => mark("end_date", e)} />
        {message("end_date")}
      </div>}
      <div className="grid gap-1">
        <label htmlFor={`${id}-body`}>Request details (avoid sensitive medical information)</label>
        <textarea {...attributes("body")} minLength={5} maxLength={2000} rows={5} className={fieldClass} onBlur={e => mark("body", e)} />
        {message("body")}
      </div>
    </>}
    <div className="grid gap-1">
      <label htmlFor={`${id}-signed_name`}>Typed signature (full name)</label>
      <input {...attributes("signed_name")} autoComplete="name" minLength={2} maxLength={160} className={fieldClass} onBlur={e => mark("signed_name", e)} />
      {message("signed_name")}
    </div>
    <div className="grid gap-1">
      <label className="flex items-start gap-2">
        <input {...attributes("consent")} type="checkbox" className="mt-1" onBlur={e => mark("consent", e)} />
        I confirm that I have reviewed this form and submit it under my verified account.
      </label>
      {message("consent")}
    </div>
    <Submit />
  </form>;
}
