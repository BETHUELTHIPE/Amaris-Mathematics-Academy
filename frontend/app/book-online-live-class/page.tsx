import { CUSTOM_CHOICE, isSchoolProgramme } from "@/lib/school-curriculum.mjs";
import type { Metadata } from "next";
import Link from "next/link";
import {
  ArrowRight,
  CalendarDays,
  CheckCircle2,
  Clock3,
  CreditCard,
  Mail,
  Video,
} from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { getLiveClassSlots } from "@/lib/live-classes";
import { requireVerifiedStudent } from "@/lib/auth";
import { getVerifiedStudentBookingName } from "@/lib/registered-booking-name";
import { getGradeLevels, programmes, subjects } from "@/lib/booking-grade-levels.mjs";
import { getBookableTutors, liveClassesAreRecorded, type BookableTutor } from "@/lib/student-api";
import { RecordingAgreement } from "@/components/site/recording-agreement";
import { LiveClassRequestForm } from "./live-class-request-form";
import { LiveClassBookingFilters } from "./live-class-booking-filters";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Book Online Live Class",
  robots: { index: false, follow: false },
  description:
    "Book a flexible-length Amaris Mathematics Academy Zoom class with an available tutor.",
};

function queryValue(value: string | string[] | undefined): string {
  return Array.isArray(value) ? value[0] ?? "" : value ?? "";
}

function formatClassTime(value: string): string {
  return new Intl.DateTimeFormat("en-ZA", {
    dateStyle: "full",
    timeStyle: "short",
    timeZone: "Africa/Johannesburg",
  }).format(new Date(value));
}

function southAfricaDate(value: Date): string {
  return new Intl.DateTimeFormat("en-CA", { dateStyle: "short", timeZone: "Africa/Johannesburg" }).format(value);
}

export default async function BookOnlineLiveClassPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  // Preserve only the supported booking choices across the verification/login
  // redirect. Untrusted query data never becomes an external redirect URL.
  const savedChoices = new URLSearchParams();
  for (const field of ["programme", "subject", "level", "customLevel", "topic", "customTopic", "date", "time", "hours"] as const) {
    const choice = queryValue(params[field]).trim();
    if (choice && choice.length <= 180) savedChoices.set(field, choice);
  }
  const savedQuery = savedChoices.toString();
  const student = await requireVerifiedStudent(`/book-online-live-class${savedQuery ? `?${savedQuery}` : ""}`);
  const registeredName = await getVerifiedStudentBookingName(student.id);

  const programme = queryValue(params.programme);
  const subject = queryValue(params.subject);
  const level = queryValue(params.level) === CUSTOM_CHOICE ? queryValue(params.customLevel).trim().slice(0, 80) : queryValue(params.level);
  const topic = (queryValue(params.topic) === CUSTOM_CHOICE ? queryValue(params.customTopic) : queryValue(params.topic)).trim().slice(0, 180);

  const validProgramme = programmes.some(([value]) => value === programme)
    ? programme
    : "";
  const validSubject = subjects.some(([value]) => value === subject)
    ? subject
    : "";

  const availability =
    validProgramme && validSubject
      ? await getLiveClassSlots({
          programme: validProgramme,
          subject: validSubject,
        })
      : { slots: [], unavailable: false };
  const availableSlots = availability.slots;

  const levels = getGradeLevels(
    validProgramme,
    availableSlots.map((slot) => slot.level),
    validSubject,
  );
  // Never treat a stale or cross-programme grade as a valid selection.
  const chosenLevel = levels.includes(level) || (validProgramme && !isSchoolProgramme(validProgramme) && level.length > 0 && level.length <= 80) ? level : "";
  const matchingSlots = chosenLevel
    ? availableSlots.filter((slot) => slot.level === chosenLevel)
    : [];

  const readyForSlot = Boolean(
    registeredName && validProgramme && validSubject && chosenLevel && topic.length >= 2,
  );

  let tutors: BookableTutor[] | null = null;
  let recorded = false;
  if (readyForSlot) {
    // Without knowing whether classes are recorded, the student could not be asked to agree.
    [tutors, recorded] = await Promise.all([getBookableTutors(), liveClassesAreRecorded()])
      .catch((): [null, boolean] => [null, false]);
  }
  const today = new Date();
  const lastDay = new Date(today.getTime() + 365 * 86_400_000);
  const wantedDate = queryValue(params.date);
  const wantedHours = Number(queryValue(params.hours));

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="border-b border-[#dce4ef] bg-white">
        <div className="mx-auto max-w-7xl px-5 py-12 lg:px-8 lg:py-16">
          <p className="eyebrow">Book online live class · Zoom</p>
          <h1 className="mt-4 max-w-4xl text-4xl font-semibold tracking-[-.045em] sm:text-5xl">
            Choose your programme, topic and tutor time.
          </h1>
          <p className="mt-5 max-w-3xl text-base leading-8 text-[#60708a]">
            Book any tutor, Monday to Sunday, day or night, for 1 to 24 hours on Zoom at <strong>R250 per hour</strong>. Your tutor accepts first, and then you pay.
            CAPS and IEB Mathematics support Grades 7–12, with a syllabus guide and chapter choices for each grade. Your booking is confirmed only after PayFast verifies the payment.
          </p>
        </div>
      </section>

      <section className="mx-auto max-w-7xl px-5 py-10 lg:px-8 lg:py-14">
        <ol className="grid gap-4 md:grid-cols-2 xl:grid-cols-4" aria-label="Booking process">
          {[
            ["1", "Choose programme", "CAPS, IEB, TVET or University"],
            ["2", "Choose subject", "Mathematics or Mathematical Literacy"],
            ["3", "Choose level & topic", "Then choose any tutor, day and time"],
            ["4", "Tutor accepts, then you pay", "Zoom details, invoice and 30-minute reminder follow your payment"],
          ].map(([number, title, detail]) => (
            <li key={number} className="rounded-2xl border border-[#dce4ef] bg-white p-5">
              <span className="grid size-9 place-items-center rounded-full bg-[#0b2a5b] text-sm font-bold text-white">
                {number}
              </span>
              <h2 className="mt-4 font-semibold">{title}</h2>
              <p className="mt-2 text-sm leading-6 text-[#60708a]">{detail}</p>
            </li>
          ))}
        </ol>

        <div className="mt-7 rounded-2xl border border-[#dce4ef] bg-white p-6" aria-label="Registered student identity">
          <h2 className="font-semibold text-[#263852]">Student first and last name — mandatory</h2>
          {registeredName ? (
            <p className="mt-2 text-sm text-[#60708a]">Registered student: <strong className="text-[#263852]">{registeredName.fullName}</strong>. This is taken from your verified account, not an editable booking field.</p>
          ) : (
            <p role="alert" className="mt-2 text-sm text-[#9b2525]">Your verified account must contain your actual registered first and last name before you can reserve a class or pay. <Link href="/account/complete-profile" className="font-semibold underline">Complete your registered first and last name securely</Link> or <Link href="/contact" className="font-semibold underline">contact Amaris support</Link> if you need assistance.</p>
          )}
        </div>

        <LiveClassBookingFilters
          initialProgramme={validProgramme}
          initialSubject={validSubject}
          initialLevel={chosenLevel}
          initialTopic={topic}
          offeredLevels={availableSlots.map((slot) => slot.level)}
        />

        <section className="mt-8 scroll-mt-28" aria-labelledby="choose-tutor-time">
          <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
            <div>
              <p className="eyebrow">Any tutor, day or night</p>
              <h2 id="choose-tutor-time" className="scroll-mt-28 mt-2 text-3xl font-semibold tracking-[-.035em]">
                Choose your tutor and time
              </h2>
            </div>
            <span className="text-sm font-semibold text-[#1f5bbd]">R250 per booked hour</span>
          </div>

          {!readyForSlot ? (
            <div className="mt-5 rounded-2xl border border-[#dce4ef] bg-white p-6 text-sm leading-7 text-[#60708a]">
              {registeredName ? "Complete the programme, subject, grade/level and topic fields above to choose a tutor and time." : "Booking is unavailable until both your registered first and last name are confirmed. No payment hold has been created."}
            </div>
          ) : tutors === null ? (
            <div role="alert" className="mt-5 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-6 text-sm leading-7 text-[#765314]">
              We could not load the tutors just now. Please refresh this page in a moment.
            </div>
          ) : (
            <LiveClassRequestForm
              recorded={recorded}
              tutors={tutors}
              programme={validProgramme}
              subject={validSubject}
              level={chosenLevel}
              topic={topic}
              attempt={crypto.randomUUID()}
              firstDate={southAfricaDate(today)}
              lastDate={southAfricaDate(lastDay)}
              initialDate={/^\d{4}-\d{2}-\d{2}$/.test(wantedDate) ? wantedDate : ""}
              initialTime={queryValue(params.time)}
              initialHours={Number.isInteger(wantedHours) && wantedHours >= 1 && wantedHours <= 24 ? wantedHours : 1}
            />
          )}
        </section>

        {readyForSlot && tutors !== null && matchingSlots.length > 0 && (
          <section className="mt-10" aria-labelledby="available-slots">
            <p className="eyebrow">Book and pay now</p>
            <h2 id="available-slots" className="mt-2 text-2xl font-semibold tracking-[-.035em]">Times tutors have already opened</h2>
            <div className="mt-5 grid gap-4 lg:grid-cols-2">
              {matchingSlots.map((slot) => {
                return (
                  <article key={slot.id} className="rounded-2xl border border-[#dce4ef] bg-white p-6">
                    <div className="flex items-start justify-between gap-4">
                      <div>
                        <p className="text-sm font-semibold text-[#1f5bbd]">{slot.tutor}</p>
                        <h3 className="mt-2 text-xl font-semibold">{slot.level} · {slot.subject_label}</h3>
                      </div>
                      <span className="rounded-full bg-[#daf5ec] px-3 py-1 text-xs font-bold text-[#13715f]">
                        Available
                      </span>
                    </div>
                    <dl className="mt-5 grid gap-3 text-sm text-[#60708a]">
                      <div className="flex items-start gap-3">
                        <CalendarDays className="mt-0.5 size-4 shrink-0 text-[#1f5bbd]" />
                        <div><dt className="sr-only">Date and time</dt><dd>{formatClassTime(slot.starts_at)}</dd></div>
                      </div>
                      <div className="flex items-start gap-3">
                        <Clock3 className="mt-0.5 size-4 shrink-0 text-[#1f5bbd]" />
                        <div><dt className="sr-only">Duration</dt><dd>{slot.duration_minutes / 60} hour(s) · R{slot.price} total</dd></div>
                      </div>
                      <div className="flex items-start gap-3">
                        <Video className="mt-0.5 size-4 shrink-0 text-[#1f5bbd]" />
                        <div><dt className="sr-only">Delivery</dt><dd>Zoom link is released after verified payment.</dd></div>
                      </div>
                    </dl>
                    <form method="get" action="/book-online-live-class/checkout" className="mt-6 grid gap-4">
                      <input type="hidden" name="slot" value={slot.id} />
                      <input type="hidden" name="topic" value={topic} />
                      <input type="hidden" name="attempt" value={crypto.randomUUID()} />
                      {recorded && <RecordingAgreement />}
                      <button type="submit" className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">
                        Choose this slot <ArrowRight className="size-4" />
                      </button>
                    </form>
                  </article>
                );
              })}
            </div>
          </section>
        )}

        <section className="mt-10 grid gap-4 md:grid-cols-3">
          {[
            [CreditCard, "Secure payment", "The server calculates R250 per selected hour; PayFast must verify the total."],
            [Mail, "Confirmation & invoice", "A confirmation email with your class details and invoice is sent after verification."],
            [CheckCircle2, "30-minute reminder", "A scheduled reminder includes your tutor, start time and Zoom link."],
          ].map(([Icon, title, detail]) => {
            const C = Icon as typeof CreditCard;
            return (
              <div key={title as string} className="rounded-2xl border border-[#dce4ef] bg-white p-6">
                <C className="size-6 text-[#1f5bbd]" />
                <h2 className="mt-4 font-semibold">{title as string}</h2>
                <p className="mt-2 text-sm leading-6 text-[#60708a]">{detail as string}</p>
              </div>
            );
          })}
        </section>
      </section>
      <Footer />
    </main>
  );
}
