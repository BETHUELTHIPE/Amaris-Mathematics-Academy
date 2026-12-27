import type { Metadata } from "next";
import Link from "next/link";
import { addLearnersAction, applyForSchool, newJoinCodeAction, removeLearnerAction, sendAgainAction } from "@/app/school/actions";
import { CopyLink } from "@/components/school/copy-link";
import { UploadLearners } from "@/components/school/upload-learners";
import { SchoolWorkspace } from "@/components/school/workspace";
import { card, field, primary, secondary } from "@/components/school/workspace-styles";
import { SchoolField } from "@/components/site/school-field";
import { requireVerifiedAccount } from "@/lib/auth";
import { getLearners, getSchool, learnerQuery, type LearnersPage, type OpenSchool, type SchoolLearner } from "@/lib/school-api";
import { mobilePattern } from "@/lib/student-registration";
import { getSiteUrl } from "@/lib/supabase/config";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Your school", robots: { index: false, follow: false } };

type Search = { q?: string; level?: string; status?: string; page?: string; saved?: string; error?: string };

export default async function SchoolPage({ searchParams }: { searchParams: Promise<Search> }) {
  await requireVerifiedAccount("/school");
  const params = await searchParams;
  const school = await getSchool().catch(() => null);
  const notes = { saved: params.saved, error: params.error };

  if (!school) return <SchoolWorkspace title="Your school" error="Your school account is not available right now. Refresh this page in a few minutes."><></></SchoolWorkspace>;
  if (school.state === "waiting") return <SchoolWorkspace title="We are checking your request" {...notes}>
    <section className={card}>
      <h2 className="text-xl font-semibold">{school.school}, {school.place}</h2>
      <p className="mt-2 max-w-prose leading-7 text-[#455775]">We telephone the school before we open its account, because it shows learners’ progress. We will email you when it is open.</p>
    </section>
  </SchoolWorkspace>;
  if (school.state !== "open") return <Apply refused={school.state === "refused" ? school.school : undefined} {...notes} />;

  const query = learnerQuery(params);
  const list = await getLearners(query).catch(() => null);
  return <SchoolWorkspace school={school} active="learners" title="Your learners" {...notes}
    description="Follow the learners who agreed to share their progress with your school.">
    <Figures school={school} />
    {school.role === "manager" && <AddLearners school={school} />}
    <LearnerList school={school} list={list} query={query} />
  </SchoolWorkspace>;
}

function Apply({ refused, ...notes }: { refused?: string; saved?: string; error?: string }) {
  return <SchoolWorkspace title="Open your school’s account" description="For a principal, head of department or teacher who may act for the school." {...notes}>
    {refused && <p className={card}>The account for {refused} is not open. <Link href="/contact" className="font-semibold text-[#1f5bbd] underline">Contact Amaris</Link> if this is a mistake, or ask again below.</p>}
    <form action={applyForSchool} className={`${card} grid max-w-3xl gap-5`}>
      <SchoolField label="Your school or college" hint="Type part of the name and choose your school from the list." />
      <div className="grid gap-5 sm:grid-cols-2">
        <label className="grid gap-2 text-sm font-semibold">Your full name<input name="name" required minLength={2} maxLength={120} autoComplete="name" className={field} /></label>
        <label className="grid gap-2 text-sm font-semibold">Your position<input name="position" required minLength={2} maxLength={80} placeholder="Principal" className={field} /></label>
        <label className="grid content-start gap-2 text-sm font-semibold">School’s telephone number<input name="phone" type="tel" required maxLength={24} pattern={mobilePattern} className={field} />
          <span className="font-normal text-[#526781]">We phone this number to check your request.</span></label>
      </div>
      <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6">
        <input name="permission" type="checkbox" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" />
        <span>I act for this school. For learners under 18, the school has permission from a parent or guardian to follow their progress. I agree to the <Link href="/terms" className="underline">Terms</Link> and <Link href="/privacy" className="underline">Privacy Policy</Link>.</span>
      </label>
      <button className={`${primary} w-full sm:w-fit`}>Ask for an account</button>
      <p className="text-sm leading-6 text-[#526781]">Are you a teacher at a school that already has an account? Ask the person who manages it to add your email address, then sign in here with it.</p>
    </form>
  </SchoolWorkspace>;
}

function Figures({ school: { counts, grades, levels } }: { school: OpenSchool }) {
  const most = Math.max(1, ...grades.map(({ learners }) => learners));
  return <section aria-label="Your learners at a glance" className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
    <dl className="grid min-w-0 grid-cols-2 gap-3">
      {[
        ["Learners who share", String(counts.agreed)],
        ["On the website this week", String(counts.active)],
        ["Average class mark", counts.mark === null ? "No marks yet" : `${counts.mark}%`],
        ["Average course progress", counts.progress === null ? "No courses yet" : `${counts.progress}%`],
      ].map(([label, value]) => <div key={label} className="flex min-w-0 flex-col-reverse justify-end rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-5">
        <dd className={`mt-1 font-bold tabular-nums tracking-tight ${/^\d/.test(value) ? "text-3xl" : "text-lg text-[#526781]"}`}>{value}</dd>
        <dt className="text-sm font-semibold text-[#455775]">{label}</dt>
      </div>)}
    </dl>
    <div className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-5">
      <h2 className="font-semibold">Learners by grade{levels.length > 0 && ` (you see ${levels.join(", ")})`}</h2>
      {grades.length ? <ul className="mt-3 grid gap-2">
        {grades.map(({ level, learners }) => <li key={level} className="grid grid-cols-[7rem_minmax(0,1fr)_2.5rem] items-center gap-3 text-sm">
          <span className="font-semibold text-[#455775]">{level}</span>
          <span aria-hidden="true" className="h-4 rounded-r bg-[#2f6fd0]" style={{ width: `${Math.max(2, (learners / most) * 100)}%` }} />
          <span className="text-right font-bold tabular-nums">{learners}</span>
        </li>)}
      </ul> : <p className="mt-2 text-sm leading-6 text-[#526781]">No learner shares their progress yet.</p>}
    </div>
  </section>;
}

function AddLearners({ school }: { school: OpenSchool }) {
  const link = `${getSiteUrl()}/join-school/${school.join_code}`;
  return <section aria-labelledby="add-learners" className={card}>
    <h2 id="add-learners" className="text-xl font-semibold">Add learners</h2>
    {school.uploads && <div className="mt-4 grid min-w-0 gap-4 border-b border-[#e6ecf4] pb-7 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:gap-7">
      <div className="min-w-0">
        <h3 className="font-semibold">Upload an Excel sheet</h3>
        <p className="mt-1 text-sm leading-6 text-[#455775]">For Grades 8 to 12 (CAPS or IEB) and NC(V) Levels 2 to 4. We give each learner a student number and email them how to sign in. Each learner chooses their own password.</p>
        <p className="mt-3 text-sm leading-6 text-[#455775]">Emails go out in turn, a few hundred a day. The learner list shows who has theirs.</p>
        {school.counts.emails > 0 && <p className="mt-3 text-sm font-semibold">{school.counts.emails === 1 ? "1 email is" : `${school.counts.emails} emails are`} waiting to go out.</p>}
      </div>
      <UploadLearners />
    </div>}
    <div className={`${school.uploads ? "mt-7" : "mt-4"} grid min-w-0 gap-7 lg:grid-cols-2`}>
      <div className="min-w-0">
        <h3 className="font-semibold">{school.uploads ? "Or share your school’s link" : "Share your school’s link"}</h3>
        <p className="mt-1 text-sm leading-6 text-[#455775]">Send the link to your class groups. Each learner signs in, or registers, and agrees to share.</p>
        <div className="mt-3"><CopyLink link={link} /></div>
        <p className="mt-3 text-sm text-[#455775]">School code: <strong className="font-mono text-base tracking-wider text-[#0b2347]">{school.join_code?.replace(/^(.{4})/, "$1-")}</strong></p>
        <form action={newJoinCodeAction} className="mt-1"><button className="min-h-11 text-sm font-semibold text-[#1f5bbd] underline underline-offset-4">Make a new link and stop this one</button></form>
      </div>
      <form action={addLearnersAction} className="min-w-0">
        <label htmlFor="learner-list" className="font-semibold">Or paste a list</label>
        <p id="learner-list-help" className="mt-1 text-sm leading-6 text-[#455775]">One learner on each line: name, email, class. You can copy the columns from Excel. We do not email them: they are asked when they sign in with that address.</p>
        <textarea id="learner-list" name="learners" required rows={4} aria-describedby="learner-list-help" placeholder={"Lerato Mokoena, lerato@example.com, 10B"}
          className="mt-3 w-full rounded-xl border border-[#cbd6e5] p-3 text-base" />
        <button className={`${primary} mt-3`}>Add learners</button>
      </form>
    </div>
  </section>;
}

const seen = new Intl.DateTimeFormat("en-ZA", { day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Johannesburg" });
const told = { waiting: "Has not answered yet", stopped: "Does not share" };
const emailed = {
  "": "", queued: "Email waiting to go out", sent: "Emailed, has not opened the account yet",
  opened: "Opened the account, has not answered yet", failed: "The email could not be sent. Check the address.",
};

function LearnerList({ school, list, query }: { school: OpenSchool; list: LearnersPage | null; query: URLSearchParams }) {
  const filtered = ["q", "level", "status"].some((name) => query.has(name));
  const download = new URLSearchParams(query);
  download.delete("page");
  const pageLink = (page: number) => { const to = new URLSearchParams(query); to.set("page", String(page)); return `/school?${to}#learners`; };
  const manager = school.role === "manager";
  return <section id="learners" aria-labelledby="learner-list-title" className={`${card} scroll-mt-4`}>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 id="learner-list-title" className="text-xl font-semibold">Learner list</h2>
      {list && list.found > 0 && <a href={`/api/school-learners?${download}`} className={secondary}>Download for Excel</a>}
    </div>
    <form action="/school" className="mt-4 grid min-w-0 gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)_auto]">
      <input name="q" type="search" defaultValue={query.get("q") ?? ""} aria-label="Name, class or student number" placeholder="Name, class or student number" className={field} />
      <select name="level" defaultValue={query.get("level") ?? ""} aria-label="Grade" className={field}>
        <option value="">All grades</option>
        {school.listed.map((level) => <option key={level}>{level}</option>)}
      </select>
      {manager && <select name="status" defaultValue={query.get("status") ?? ""} aria-label="Sharing" className={field}>
        <option value="">All answers</option>
        <option value="agreed">Shares ({school.counts.agreed})</option>
        <option value="waiting">Has not answered ({school.counts.waiting})</option>
        <option value="stopped">Does not share ({school.counts.stopped})</option>
      </select>}
      <button className={secondary}>Find</button>
    </form>
    {!list ? <p role="alert" className="mt-5">The learner list is not available right now. Refresh this page to try again.</p>
      : !list.learners.length ? <p className="mt-5 leading-7 text-[#455775]">{filtered ? "No learner matches. Try another name or grade."
        : manager ? "Nobody is on your list yet. Share your school’s link to start." : "No learner in your grades shares their progress yet."}</p>
        : <>
          <ul className="mt-4 divide-y divide-[#e6ecf4]">{list.learners.map((learner) => <LearnerRow key={learner.id} learner={learner} />)}</ul>
          {list.pages > 1 && <nav aria-label="Pages of the learner list" className="mt-4 flex items-center justify-between gap-3">
            {list.page > 1 ? <Link href={pageLink(list.page - 1)} prefetch={false} className={secondary}>Previous</Link> : <span />}
            <span className="text-sm font-semibold">Page {list.page} of {list.pages}</span>
            {list.page < list.pages ? <Link href={pageLink(list.page + 1)} prefetch={false} className={secondary}>Next</Link> : <span />}
          </nav>}
        </>}
  </section>;
}

function LearnerRow({ learner }: { learner: SchoolLearner }) {
  const { id, name, class_name, status, email, invite, student_number, level, curriculum, mark, attended, missed, progress, last_seen } = learner;
  const shares = status === "agreed";
  const about = [level && (level.startsWith("NCV") ? level : `${level} ${curriculum}`), class_name && `Class ${class_name}`, student_number, !shares && name && email].filter(Boolean).join(" · ");
  return <li className="grid min-w-0 gap-3 py-4 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] md:items-center">
    <div className="min-w-0 [overflow-wrap:anywhere]">
      {shares ? <Link href={`/school/learners/${id}`} prefetch={false} className="inline-flex min-h-6 font-semibold text-[#1f5bbd] hover:underline">{name || "Learner"}</Link>
        : <p className="font-semibold">{name || email}</p>}
      <p className="text-sm text-[#526781]">{about}</p>
    </div>
    {shares ? <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
      {[
        ["Class mark", mark === null ? "None yet" : `${mark}%`],
        ["Attended", attended + missed ? `${attended} of ${attended + missed}` : "None yet"],
        ["Courses", progress === null ? "None yet" : `${progress}% done`],
        ["Last seen", last_seen ? seen.format(new Date(last_seen)) : "Not yet"],
      ].map(([label, value]) => <div key={label} className="min-w-0"><dt className="text-[#526781]">{label}</dt><dd className="font-semibold tabular-nums">{value}</dd></div>)}
    </dl> : <div className="flex flex-wrap items-center justify-between gap-x-4 text-sm font-semibold text-[#526781]">
      <p className={invite === "failed" ? "text-red-800" : ""}>{emailed[invite] || told[status]}</p>
      <div className="flex gap-5 text-[#1f5bbd]">
        {invite && invite !== "queued" && <form action={sendAgainAction}>
          <input type="hidden" name="learner" value={id} />
          <button aria-label={`Send ${name || email} a new email`} className="min-h-11 underline underline-offset-4">Send again</button>
        </form>}
        <form action={removeLearnerAction}>
          <input type="hidden" name="learner" value={id} />
          <button aria-label={`Remove ${name || email} from the list`} className="min-h-11 underline underline-offset-4">Remove</button>
        </form>
      </div>
    </div>}
  </li>;
}
