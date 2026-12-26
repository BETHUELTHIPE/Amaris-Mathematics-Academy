import { chooseNewYearGrade } from "@/app/dashboard/learning-profile/actions";
import type { NewYear } from "@/lib/student-api";

/** Asked once in each new school year. Shows nothing when there is nothing to answer. */
export function NewYearGrade({ newYear }: { newYear: NewYear | null }) {
  if (!newYear?.choices.length) return null;
  const [next, same] = newYear.choices;
  const button = "min-h-12 rounded-xl px-5 py-3 font-semibold";
  return <section aria-labelledby="new-year-grade" className="mb-4 rounded-2xl border border-[#f0d692] bg-[#fff8e6] p-5 text-[#0b2347]">
    <h2 id="new-year-grade" className="text-lg font-semibold">Which grade are you in this year ({newYear.school_year})?</h2>
    <p className="mt-1 text-sm leading-6">We then show the right lessons and papers. Courses you already paid for stay open. You can answer once a year.</p>
    <form action={chooseNewYearGrade} className="mt-4 flex flex-wrap gap-3">
      <button name="academicLevel" value={next} className={`${button} bg-[#0b2a5b] text-white`}>I moved up to {next}</button>
      <button name="academicLevel" value={same} className={`${button} border border-[#b9c6d8] bg-white`}>I am still in {same}</button>
    </form>
  </section>;
}
