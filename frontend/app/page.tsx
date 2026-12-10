/* eslint-disable @next/next/no-html-link-for-pages -- public homepage CTAs intentionally use full-page anchors to avoid Link hydration and prefetch work */
import Image from "next/image";
import { Suspense } from "react";
import { preload } from "react-dom";
import { ArrowRight, BookOpenCheck, Check, CirclePlay, GraduationCap, ShieldCheck } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { AmarisAssistantLauncher } from "@/components/site/amaris-assistant-launcher";
import { formatRand } from "@/lib/courses";
import { academyBrand } from "@/lib/brand";
import { getManagedCourses } from "@/lib/cms";

function FeaturedCoursesPlaceholder() {
  return (
    <div className="mt-10 grid gap-5 lg:grid-cols-3" aria-hidden="true">
      {Array.from({ length: 3 }, (_, index) => (
        <div key={index} className="flex min-h-[360px] flex-col rounded-3xl border border-[#dce4ef] bg-white p-7">
          <div className="h-6 w-24 rounded-full bg-[#edf3ff]" />
          <div className="mt-10 h-8 w-4/5 rounded-lg bg-[#edf1f6]" />
          <div className="mt-4 h-16 w-full rounded-lg bg-[#edf1f6]" />
          <div className="mt-auto h-9 w-36 rounded-lg bg-[#edf3ff]" />
        </div>
      ))}
    </div>
  );
}

async function FeaturedCourses() {
  const courses = await getManagedCourses();
  const featured = courses.filter((course) => course.featured);
  return (
        <div className="mt-10 grid gap-5 lg:grid-cols-3">{featured.map((course, index) => <article key={course.slug} className="group flex min-h-[360px] flex-col rounded-3xl border border-[#dce4ef] bg-white p-7 shadow-[0_20px_55px_rgba(7,21,45,.055)] transition hover:-translate-y-1 hover:shadow-[0_25px_70px_rgba(7,21,45,.1)]"><div className="flex items-center justify-between"><span className="rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold text-[#1f5bbd]">{course.curriculum}</span><span className="text-sm font-semibold text-[#60708a]">0{index+1}</span></div><h3 className="mt-10 text-3xl font-semibold leading-tight tracking-[-0.035em]">{course.title}</h3><p className="mt-4 text-sm leading-7 text-[#60708a]">{course.description}</p><div className="mt-auto flex items-end justify-between pt-8"><div><p className="text-xs text-[#60708a]">{course.lessons} lessons · {course.hours} hours</p><p className="mt-1 text-2xl font-bold">{formatRand(course.price)}</p></div><a href={`/courses/${course.slug}`} className="grid size-12 place-items-center rounded-full bg-[#0b2a5b] text-white transition group-hover:bg-[#2767d8]" aria-label={`View ${course.title}`}><ArrowRight className="size-5" /></a></div></article>)}</div>
  );
}

function InitialHeaderShell() {
  // Same 36px + 80px header footprint while the managed site branding
  // and navigation are fetched. Keep the public hero in the first stream.
  return (
    <div className="sticky top-0 z-50 bg-[#07152d] text-white" aria-hidden="true">
      <div className="h-9 border-b border-white/10 bg-[#041026]" />
      <div className="mx-auto flex h-20 max-w-7xl items-center gap-3 px-5 lg:px-8">
        <Image
          src={academyBrand.logoPath}
          alt=""
          width={56}
          height={56}
          loading="eager"
          unoptimized
          className="size-12 shrink-0 rounded-xl bg-white object-contain p-1 sm:size-14"
        />
        <span className="font-semibold tracking-tight">Amaris <span className="hidden text-white/60 sm:inline">Mathematics Academy</span></span>
      </div>
    </div>
  );
}

export default function Home() {
  preload("/amaris-math-hero.webp", { as: "image", fetchPriority: "high", media: "(min-width: 640px)" });
  return (
    <main className="home-shell min-h-screen bg-[#f5f7fb] text-[#0a1b36]">
      <Suspense fallback={<InitialHeaderShell />}><Header /></Suspense>
      <section className="relative isolate overflow-hidden bg-[#07152d] text-white">
        {/* Direct delivery avoids the Vinext image optimizer path while keeping the LCP image discoverable in the initial HTML. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/amaris-math-hero.webp" alt="A student working through mathematics in a focused study environment" width={1600} height={900} fetchPriority="high" loading="eager" decoding="async" className="absolute inset-0 hidden h-full w-full object-cover object-[62%_center] sm:block" />
        <div className="absolute inset-0 bg-[linear-gradient(90deg,#07152d_0%,rgba(7,21,45,.95)_34%,rgba(7,21,45,.66)_54%,rgba(7,21,45,.04)_100%)]" />
        <div className="graph-paper absolute inset-0 hidden opacity-15 sm:block" />
        <div className="relative mx-auto grid min-h-[600px] max-w-7xl items-center px-5 py-16 sm:min-h-[690px] sm:py-20 lg:px-8">
          <div className="max-w-2xl rounded-[2rem] bg-[#07152d] p-6 sm:p-9 sm:shadow-[0_28px_90px_rgba(0,0,0,.24)]">
            <div className="mb-7 inline-flex items-center gap-2 rounded-full border border-white/20 bg-white/8 px-4 py-2 text-sm text-white/80"><span className="size-2 rounded-full bg-[#ffcc66]" /> Mathematics for school, TVET & university</div>
            <h1 className="text-[clamp(2.15rem,9vw,3rem)] font-semibold leading-[1.04] tracking-[-0.055em] sm:text-6xl lg:text-[5.4rem]">Master mathematics,<br /><span className="text-[#ffcc66]">one clear step</span> at a time.</h1>
            <p className="mt-7 max-w-xl text-lg leading-8 text-white/70">Structured lessons, worked examples and deliberate practice—built to turn uncertainty into confident problem-solving.</p>
            <div className="mt-9 flex flex-col gap-3 sm:flex-row">
              <a href="/courses" className="inline-flex items-center justify-center gap-2 rounded-full bg-[#ffcc66] px-6 py-3.5 font-bold text-[#07152d] transition hover:bg-[#ffd780]">Browse courses <ArrowRight className="size-4" /></a>
              <a href="/how-it-works" className="inline-flex items-center justify-center gap-2 rounded-full border border-white/25 bg-white/8 px-6 py-3.5 font-semibold text-white transition hover:bg-white/15"><CirclePlay className="size-4" /> See how it works</a>
            </div>
            <div className="mt-10 flex flex-wrap gap-x-6 gap-y-3 text-sm text-white/65"><span className="flex items-center gap-2"><Check className="size-4 text-[#ffcc66]" /> Learn at your pace</span><span className="flex items-center gap-2"><Check className="size-4 text-[#ffcc66]" /> Track every lesson</span><span className="flex items-center gap-2"><Check className="size-4 text-[#ffcc66]" /> Secure PayFast checkout</span></div>
          </div>
        </div>
      </section>

      <section className="relative z-10 mx-auto -mt-9 max-w-7xl px-5 lg:px-8" aria-label="Platform highlights">
        <div className="grid divide-y divide-[#dce4ef] overflow-hidden rounded-3xl border border-[#dce4ef] bg-white shadow-[0_22px_70px_rgba(7,21,45,.12)] sm:grid-cols-3 sm:divide-x sm:divide-y-0">
          {[["6","focused programmes","A concise catalogue without distractions"],["220+","guided lessons","Clear explanations and deliberate practice"],["3","learning pathways","School, TVET and university mathematics"]].map(([value,label,description]) => <div key={label} className="p-6 sm:p-7"><div className="text-3xl font-bold tracking-tight text-[#0b2a5b]">{value}</div><div className="mt-1 font-semibold">{label}</div><div className="mt-2 text-sm leading-6 text-[#60708a]">{description}</div></div>)}
        </div>
      </section>

      <section className="home-deferred-featured mx-auto max-w-7xl px-5 py-24 lg:px-8">
        <div className="flex flex-col justify-between gap-5 md:flex-row md:items-end"><div><p className="eyebrow">Featured courses</p><h2 className="section-title mt-3">Choose the next result<br />you want to earn.</h2></div><a href="/courses" className="inline-flex items-center gap-2 font-bold text-[#1f5bbd]">View all mathematics courses <ArrowRight className="size-4" /></a></div>
        <Suspense fallback={<FeaturedCoursesPlaceholder />}><FeaturedCourses /></Suspense>
      </section>

      <section className="home-deferred-steps mx-auto max-w-7xl px-5 py-24 lg:px-8">
        <div className="text-center"><p className="eyebrow">A clearer way to learn</p><h2 className="section-title mt-3">From registration to real progress.</h2></div>
        <div className="mt-14 grid gap-5 md:grid-cols-3">{[[GraduationCap,"01","Choose your level","Find the mathematics pathway that matches your curriculum, grade and goal."],[ShieldCheck,"02","Enrol securely","Create your profile first, then complete payment through PayFast or Google Pay."],[BookOpenCheck,"03","Learn and measure","Continue from where you stopped, complete practice and see your progress grow."]].map(([Icon,number,title,copy]) => {const C = Icon as typeof GraduationCap; return <div key={title as string} className="rounded-3xl border border-[#dce4ef] bg-white p-7"><div className="flex items-center justify-between"><span className="grid size-12 place-items-center rounded-2xl bg-[#edf3ff] text-[#1f5bbd]"><C className="size-6" /></span><span className="font-mono text-sm text-[#60708a]">{number as string}</span></div><h3 className="mt-8 text-2xl font-semibold">{title as string}</h3><p className="mt-3 text-sm leading-7 text-[#60708a]">{copy as string}</p></div>})}</div>
      </section>

      <section className="home-deferred-cta px-5 pb-24 lg:px-8"><div className="mx-auto flex max-w-7xl flex-col justify-between gap-8 overflow-hidden rounded-[2rem] bg-[#ffcc66] p-8 sm:p-12 lg:flex-row lg:items-center"><div><p className="text-sm font-bold uppercase tracking-[.16em] text-[#0b2a5b]">Start where you are</p><h2 className="mt-3 max-w-2xl text-4xl font-semibold leading-tight tracking-[-.04em] text-[#07152d] sm:text-5xl">Your next mathematics breakthrough starts with one lesson.</h2></div><a href="/courses" className="inline-flex shrink-0 items-center justify-center gap-2 rounded-full bg-[#07152d] px-7 py-4 font-bold text-white">Explore courses <ArrowRight className="size-4" /></a></div></section>
      <AmarisAssistantLauncher />
      {process.env.COURSE_SUBSCRIPTIONS_SANDBOX_ENABLED === "true" ? (
          <section className="mx-auto max-w-6xl px-4 py-8 sm:px-6" aria-labelledby="subscription-preview-title">
            <h2 id="subscription-preview-title" className="text-2xl font-bold text-[#102745]">Curriculum subscription preview</h2>
            <p className="mt-2">Compare four- and eight-month plans in the test environment. No real payment.</p>
            <a href="/subscriptions" className="mt-4 inline-block font-semibold underline">Compare subscription plans</a>
          </section>
        ) : null}
        <Footer />
    </main>
  );
}
