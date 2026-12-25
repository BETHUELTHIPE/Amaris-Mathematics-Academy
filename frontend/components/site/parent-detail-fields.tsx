"use client";

import { useState } from "react";
import { StudentDetailField } from "@/components/site/student-detail-field";

const choices = [["no", "Under 18"], ["yes", "18 or older"]] as const;

/** How old the student is, and the parent or guardian who gets progress reports. Under 18 must give one; an adult may. */
export function ParentDetailFields() {
  const [adult, setAdult] = useState<string>("");

  return <div className="grid gap-5">
    <fieldset>
      <legend className="text-sm font-semibold text-[#263852]">How old is the student?</legend>
      <div className="mt-2 grid gap-3 sm:grid-cols-2">
        {choices.map(([value, label]) => <label key={value} className="flex min-h-12 items-center gap-3 rounded-xl border border-[#cbd6e5] bg-white px-4 text-sm font-semibold text-[#263852]">
          <input type="radio" name="adult" value={value} required checked={adult === value} onChange={() => setAdult(value)} className="size-4 accent-[#1f5bbd]" />{label}
        </label>)}
      </div>
    </fieldset>
    {adult && <div className="grid gap-4 rounded-xl bg-[#f5f7fb] p-4">
      <p className="text-sm leading-6 text-[#52617a]">
        {adult === "no"
          ? "We email a progress report to your parent or guardian every two weeks. First we ask them to agree."
          : "If you like, a parent or someone who supports you can get your progress report every two weeks. Leave this empty if not."}
      </p>
      <div className="grid gap-5 sm:grid-cols-2">
        <StudentDetailField label={adult === "no" ? "Parent’s or guardian’s full name" : "Their full name"} name="parentName" autoComplete="off" minLength={2} maxLength={120} required={adult === "no"} />
        <StudentDetailField label={adult === "no" ? "Parent’s or guardian’s email" : "Their email address"} name="parentEmail" type="email" autoComplete="off" maxLength={254} required={adult === "no"} hint="Not your own email address." />
      </div>
    </div>}
  </div>;
}
