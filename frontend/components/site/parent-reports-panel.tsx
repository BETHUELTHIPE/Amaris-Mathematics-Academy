import { removeParentAction, saveParentAction } from "@/app/dashboard/account/actions";
import { StudentDetailField } from "@/components/site/student-detail-field";
import type { StudentParent } from "@/lib/student-api";

const states = {
  none: "Nobody gets your progress reports.",
  waiting: "We are waiting for them to open our email and agree. No report is sent before that.",
  confirmed: "They agreed and get your report every two weeks.",
  stopped: "They stopped the reports. They can start them again from the link in our email.",
};

export function ParentReportsPanel({ parent, saved, error }: { parent: StudentParent | null; saved: boolean; error?: string }) {
  return <section className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5 sm:p-7 xl:col-span-2" aria-labelledby="account-parent">
    <h2 id="account-parent" className="text-xl font-semibold text-[#0b2a5b]">Progress reports for your parent</h2>
    <p className="mt-4 max-w-prose text-sm leading-6 text-[#455775]">Every two weeks we email a report of your classes, homework, marks, courses, lessons and payments. Your messages to our support team and to the assistant are never in it.</p>
    {error && <p role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">{error}</p>}
    {!parent ? <p role="alert" className="mt-4 text-sm font-semibold text-[#455775]">These details are not available right now. Refresh the page to try again.</p> : <>
      {parent.email && <p className="mt-4 text-sm text-[#0b2347] [overflow-wrap:anywhere]"><strong>{parent.name}</strong>, {parent.email}</p>}
      <p role="status" className="mt-2 text-sm font-semibold text-[#166752]">{saved ? "Saved. " : ""}{states[parent.status]}</p>
      {parent.can_change ? <form action={saveParentAction} className="mt-5 grid max-w-2xl gap-4 sm:grid-cols-2">
        <StudentDetailField label="Parent’s or guardian’s full name" name="parentName" autoComplete="off" minLength={2} maxLength={120} defaultValue={parent.name} />
        <StudentDetailField label="Parent’s or guardian’s email" name="parentEmail" type="email" autoComplete="off" maxLength={254} defaultValue={parent.email} />
        <button type="submit" className="min-h-12 w-full rounded-xl bg-[#0b2a5b] px-4 py-3 text-sm font-semibold text-white hover:bg-[#123d79] sm:w-fit">{parent.email ? "Save changes" : "Add this person"}</button>
      </form> : <p className="mt-3 text-sm text-[#455775]">Contact Amaris if these details need to change.</p>}
      {parent.is_adult && ["waiting", "confirmed"].includes(parent.status) && <form action={removeParentAction} className="mt-3">
        <button type="submit" className="min-h-11 text-sm font-semibold text-[#1f5bbd] underline underline-offset-4">Stop sharing my reports</button>
      </form>}
    </>}
  </section>;
}
