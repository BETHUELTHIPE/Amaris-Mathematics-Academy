import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { addPersonAction, removePersonAction } from "@/app/school/actions";
import { SchoolWorkspace } from "@/components/school/workspace";
import { card, field, primary, secondary } from "@/components/school/workspace-styles";
import { getPeople, requireSchool } from "@/lib/school-api";
import { offeredLevels } from "@/lib/student-curriculum";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Teachers at your school", robots: { index: false, follow: false } };

const levels = [...offeredLevels("caps"), ...offeredLevels("ncv")];

export default async function PeoplePage({ searchParams }: { searchParams: Promise<{ saved?: string; error?: string }> }) {
  const [school, notes] = await Promise.all([requireSchool("/school/people"), searchParams]);
  if (school.role !== "manager") redirect("/school");
  const people = await getPeople().catch(() => null);
  return <SchoolWorkspace school={school} active="people" title="Teachers" saved={notes.saved} error={notes.error}
    description="People who can sign in for your school. They sign in with their own email address and password.">
    <section aria-labelledby="who" className={card}>
      <h2 id="who" className="text-xl font-semibold">Who can sign in</h2>
      {!people ? <p role="alert" className="mt-3">This list is not available right now. Refresh the page to try again.</p>
        : <ul className="mt-3 divide-y divide-[#e6ecf4]">
          {people.map((person) => <li key={person.id} className="flex flex-wrap items-center justify-between gap-3 py-4">
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <p className="font-semibold">{person.name}{person.you && " (you)"}</p>
              <p className="text-sm text-[#526781]">{person.email}</p>
              <p className="mt-1 text-sm font-semibold text-[#455775]">{person.role === "manager" ? "Manager: sees every learner, adds learners and teachers"
                : `Teacher: sees ${person.levels.length ? person.levels.join(", ") : "every grade"}`}{!person.signed_in && ". Has not signed in yet"}</p>
            </div>
            {!person.you && <form action={removePersonAction}>
              <input type="hidden" name="person" value={person.id} />
              <button aria-label={`Remove ${person.name}`} className={secondary}>Remove</button>
            </form>}
          </li>)}
        </ul>}
    </section>
    <form action={addPersonAction} aria-labelledby="add-person" className={`${card} grid gap-5`}>
      <h2 id="add-person" className="text-xl font-semibold">Add a teacher</h2>
      <div className="grid gap-5 sm:grid-cols-2">
        <label className="grid gap-2 text-sm font-semibold">Full name<input name="name" required minLength={2} maxLength={120} autoComplete="off" className={field} /></label>
        <label className="grid gap-2 text-sm font-semibold">Email address<input name="email" type="email" required maxLength={254} autoComplete="off" className={field} /></label>
        <label className="grid gap-2 text-sm font-semibold">What they may do
          <select name="role" defaultValue="teacher" className={field}>
            <option value="teacher">See learners’ progress</option>
            <option value="manager">Manage the whole account</option>
          </select></label>
      </div>
      <fieldset className="min-w-0">
        <legend className="text-sm font-semibold">Grades this teacher sees</legend>
        <p className="mt-1 text-sm text-[#526781]">Leave all of them empty for every grade.</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {levels.map((level) => <label key={level} className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-[#cbd6e5] px-3 text-sm font-semibold has-checked:border-[#1f5bbd] has-checked:bg-[#edf4ff]">
            <input type="checkbox" name="levels" value={level} className="size-4 accent-[#1f5bbd]" />{level}</label>)}
        </div>
      </fieldset>
      <button className={`${primary} w-full sm:w-fit`}>Add teacher</button>
    </form>
  </SchoolWorkspace>;
}
