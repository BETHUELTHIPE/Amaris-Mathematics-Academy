import { answerSchoolSharing } from "@/app/dashboard/learning-profile/actions";
import type { SchoolSharing } from "@/lib/student-api";

const primary = "min-h-12 rounded-xl bg-[#0b2a5b] px-5 py-3 font-semibold text-white";
const secondary = "min-h-12 rounded-xl border border-[#b9c6d8] bg-white px-5 py-3 font-semibold text-[#0b2347]";

export const whatSchoolsSee = "your name, student number, grade, live classes, attendance, homework, marks, courses and when you last used the website";
export const whatSchoolsNeverSee = "your email address, cell number, payments or messages";

/** A school that added this student and waits for an answer. Shows nothing when no school asks. */
export function SchoolRequests({ schools }: { schools: SchoolSharing[] }) {
  return <>{schools.filter(({ status }) => status === "waiting").map(({ id, school, place }) =>
    <section key={id} aria-labelledby={`school-asks-${id}`} className="mb-4 rounded-2xl border border-[#b7d0f0] bg-[#edf4ff] p-5 text-[#0b2347]">
      <h2 id={`school-asks-${id}`} className="text-lg font-semibold">Share your progress with {school}?</h2>
      <p className="mt-1 text-sm leading-6">{place}. If you agree, your school and its teachers see {whatSchoolsSee}. They never see {whatSchoolsNeverSee}. If you are under 18, ask your parent or guardian first. You can stop at any time.</p>
      <form action={answerSchoolSharing} className="mt-4 flex flex-wrap gap-3">
        <input type="hidden" name="school" value={id} />
        <button name="answer" value="agree" className={primary}>Yes, share my progress</button>
        <button name="answer" value="stop" className={secondary}>No, do not share</button>
      </form>
    </section>)}</>;
}

/** Every school that has an answer from this student, so that they can change their mind. */
export function SchoolSharingPanel({ schools }: { schools: SchoolSharing[] }) {
  const answered = schools.filter(({ status }) => status !== "waiting");
  return <div id="schools" className="mt-4 scroll-mt-6">
    <SchoolRequests schools={schools} />
    {answered.length > 0 && <section aria-labelledby="schools-sharing" className="rounded-2xl border border-[#dce4ef] bg-white p-5">
      <h2 id="schools-sharing" className="text-lg font-semibold text-[#0b2347]">Who sees your progress</h2>
      <p className="mt-1 text-sm leading-6 text-[#455775]">A school that you share with sees {whatSchoolsSee}. It never sees {whatSchoolsNeverSee}.</p>
      <ul className="mt-3 divide-y divide-[#e6ecf4]">
        {answered.map(({ id, school, place, status }) => <li key={id} className="flex flex-wrap items-center justify-between gap-3 py-3">
          <div className="min-w-0"><p className="font-semibold text-[#0b2347]">{school}</p>
            <p className="text-sm text-[#455775]">{place}. {status === "agreed" ? "Sees your progress." : "Does not see your progress."}</p></div>
          <form action={answerSchoolSharing}>
            <input type="hidden" name="school" value={id} />
            {status === "agreed"
              ? <button name="answer" value="stop" className={secondary}>Stop sharing</button>
              : <button name="answer" value="agree" className={secondary}>Share again</button>}
          </form>
        </li>)}
      </ul>
    </section>}
  </div>;
}
