/* eslint-disable @next/next/no-html-link-for-pages -- public homepage CTAs intentionally use full-page anchors to avoid Link hydration and prefetch work */
import Image from "next/image";
import { Suspense, type CSSProperties } from "react";
import { preload } from "react-dom";
import { ArrowRight, Check, CirclePlay, PlaySquare, Presentation, SquarePen } from "lucide-react";
import { Header } from "@/components/site/header";
import { HeaderNavigation } from "@/components/site/header-navigation";
import { Footer } from "@/components/site/footer";
import { WorkedExample } from "@/components/site/worked-example";
import { AmarisAssistantLauncher } from "@/components/site/amaris-assistant-launcher";
import { formatRand } from "@/lib/courses";
import { academyBrand } from "@/lib/brand";
import { defaultHeaderNavigation, getManagedCourses } from "@/lib/cms";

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
    <div className="mt-10 grid gap-5 lg:grid-cols-3">
      {featured.map((course) => (
        <article key={course.slug} className="group relative flex min-h-[340px] flex-col rounded-3xl border border-[#dce4ef] bg-white p-7 transition duration-300 hover:-translate-y-1 hover:border-[#b9cbe6] hover:shadow-[0_25px_60px_rgba(7,21,45,.12)]">
          <p className="text-sm font-semibold text-[#526280]"><span className="text-[#1f5bbd]">{course.curriculum}</span> · {course.level}</p>
          <h3 className="mt-5 text-[1.75rem] font-bold leading-tight tracking-[-.025em]">{course.title}</h3>
          <p className="mt-4 text-base leading-7 text-[#526280]">{course.description}</p>
          <div className="mt-auto pt-7"><div className="flex items-end justify-between border-t border-[#e6ecf4] pt-6">
            <div>
              <p className="text-2xl font-bold tabular-nums">{formatRand(course.price)}</p>
              <p className="mt-1 text-sm text-[#526280]">{course.lessons} lessons · {course.hours} hours</p>
            </div>
            {/* The link covers the whole card, so any part of it can be tapped. */}
            <a href={`/courses/${course.slug}`} className="grid size-12 place-items-center rounded-full bg-[#0b2a5b] text-white transition after:absolute after:inset-0 after:rounded-3xl group-hover:bg-[#2767d8]" aria-label={`View ${course.title}`}><ArrowRight className="size-5" /></a>
          </div></div>
        </article>
      ))}
    </div>
  );
}

function InitialHeaderShell() {
  // Same 36px + 80px header footprint while the managed site branding
  // and navigation are fetched. Keep the public hero in the first stream.
  // Without JavaScript the streamed header never replaces this shell, so it
  // carries its own working menu.
  const account = <><a href="/login" className="p-3 text-sm font-semibold">Log in</a><a href="/register" className="p-3 text-sm font-semibold">Register</a></>;
  return (
    <div className="site-header sticky -top-9 z-50 bg-[#07152d] text-white">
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
        <noscript className="ml-auto"><HeaderNavigation links={defaultHeaderNavigation()} desktopAccount={account} mobileAccount={account} /></noscript>
      </div>
    </div>
  );
}

/** Phones do not download the photograph; they get this drawn curve instead. */
function PhoneCurve() {
  return (
    <svg viewBox="0 0 390 560" preserveAspectRatio="xMidYMax slice" aria-hidden="true" className="absolute inset-0 h-full w-full text-white sm:hidden" style={{ "--plot": "rgba(120,168,240,.34)" } as CSSProperties}>
      <g className="plot-grid" style={{ opacity: 0.06 }}>
        {[0, 1, 2, 3, 4, 5, 6, 7].map((n) => <path key={n} d={`M${22 + n * 50} 0V560`} />)}
        {[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => <path key={n} d={`M0 ${30 + n * 50}H390`} />)}
      </g>
      <path className="plot-line" pathLength={1} d="M-10 545C150 540 270 470 320 300S372 60 400 -20" />
    </svg>
  );
}

const journey = [
  ["Choose your level", "Find the pathway that matches your curriculum, grade and goal."],
  ["Enrol securely", "Create your profile, then pay through PayFast or Google Pay."],
  ["Learn and measure", "Continue from where you stopped and see your progress grow."],
];

/** Three steps drawn as a staircase. On a phone they stack beside one line. */
function Staircase() {
  return (
    <ol data-play className="relative mt-12 grid gap-10 border-l-2 border-[#dce4ef] pl-7 md:mt-0 md:grid-cols-3 lg:-mt-28 md:gap-0 md:border-0 md:pl-0">
      {journey.map(([title, copy], index) => (
        <li key={title} className={`relative ${["md:pt-56", "md:pt-28", "md:pt-0"][index]}`}>
          <div aria-hidden="true" className="relative hidden h-28 md:block" style={{ "--at": `${0.2 + index * 0.5}s` } as CSSProperties}>
            {index > 0 && <span className="stair-riser absolute left-0 top-0 h-full w-[3px] rounded-full bg-[#2767d8]" style={{ top: "100%", "--at": `${index * 0.5}s` } as CSSProperties} />}
            <span className="stair-tread absolute bottom-0 left-0 h-[3px] w-full rounded-full bg-[#2767d8]" />
          </div>
          <span aria-hidden="true" className="absolute -left-9 top-2 size-4 rounded-full border-4 border-[#f5f7fb] bg-[#2767d8] md:hidden" />
          <div className="step-in md:pl-6 md:pt-6" style={{ "--at": `${0.4 + index * 0.45}s` } as CSSProperties}>
            <h3 className="text-2xl font-bold tracking-[-.02em]">{title}</h3>
            <p className="mt-2 max-w-xs text-base leading-7 text-[#526280]">{copy}</p>
          </div>
        </li>
      ))}
    </ol>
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
        <img src="/amaris-math-hero.webp" alt="A student working through mathematics in a focused study environment" width={1600} height={900} fetchPriority="high" loading="eager" decoding="async" className="hero-settle absolute inset-0 hidden h-full w-full object-cover object-[62%_center] sm:block" />
        <div className="absolute inset-0 hidden bg-[linear-gradient(90deg,#07152d_0%,rgba(7,21,45,.94)_36%,rgba(7,21,45,.5)_58%,rgba(7,21,45,0)_78%)] sm:block" />
        <PhoneCurve />
        <div className="relative mx-auto max-w-7xl px-5 pb-28 pt-14 sm:pb-32 sm:pt-16 lg:px-8 lg:pt-20">
          <div className="hero-rise max-w-[48rem]">
            <h1 className="text-[clamp(2.6rem,11.5vw,3.4rem)] font-extrabold leading-[1.02] tracking-[-.035em] sm:text-6xl lg:text-[4.75rem]">Master mathematics, <span className="block whitespace-nowrap text-[#ffcc66]">one clear step</span> at a time.</h1>
            <p className="mt-6 max-w-xl text-lg leading-8 text-white/80 sm:text-xl sm:leading-9">Structured lessons, worked examples and deliberate practice for school, TVET and university students.</p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <a href="/courses" className="inline-flex min-h-13 items-center justify-center gap-2 rounded-full bg-[#ffcc66] px-7 py-3.5 font-bold text-[#07152d] transition hover:bg-[#ffd780]">Browse courses <ArrowRight className="size-4" /></a>
              <a href="/how-it-works" className="inline-flex min-h-13 items-center justify-center gap-2 rounded-full border border-white/30 bg-[#07152d]/50 px-7 py-3.5 font-semibold text-white transition hover:bg-white/15"><CirclePlay className="size-4" /> See how it works</a>
            </div>
            <ul className="mt-8 flex flex-wrap gap-x-6 gap-y-3 text-sm text-white/80">
              {["Learn at your pace", "Track every lesson", "Secure PayFast checkout"].map((item) => <li key={item} className="flex items-center gap-2"><Check className="size-4 text-[#ffcc66]" /> {item}</li>)}
            </ul>
          </div>
        </div>
      </section>

      <section className="relative z-10 mx-auto -mt-16 max-w-7xl px-5 lg:px-8" aria-label="A worked example, one step at a time"><WorkedExample /></section>

      <section className="home-deferred-ways mx-auto max-w-7xl px-5 pt-24 lg:px-8 lg:pt-32">
        <h2 className="section-title max-w-3xl">Three ways to get unstuck.</h2>
        <div data-reveal className="mt-10 grid gap-5 lg:grid-cols-[1.25fr_1fr]">
          <a href="/book-online-live-class" className="group flex flex-col justify-between gap-14 rounded-3xl bg-[#0b2a5b] p-7 text-white transition duration-300 hover:bg-[#0e3470] sm:p-10 lg:row-span-2">
            <Presentation className="size-9 text-[#ffcc66]" aria-hidden="true" />
            <span>
              <span className="block font-(family-name:--font-display) text-3xl font-bold tracking-[-.025em] sm:text-4xl">Book a live class</span>
              <span className="mt-4 block max-w-md text-lg leading-8 text-white/80">Choose a tutor and a time that suits you, then work through your questions together online.</span>
              <span className="mt-7 inline-flex items-center gap-2 font-bold text-[#ffcc66]">Find a time <ArrowRight className="size-4 transition-transform group-hover:translate-x-1" /></span>
            </span>
          </a>
          {[
            { href: "/courses", Icon: SquarePen, title: "Follow a course", copy: "Lessons, worked examples and practice in a clear order, at your own pace." },
            { href: "/request-a-video", Icon: PlaySquare, title: "Request a topic video", copy: "Tell us which topic you are stuck on and ask for a video lesson about it." },
          ].map(({ href, Icon, title, copy }) => (
            <a key={href} href={href} className="group flex gap-5 rounded-3xl border border-[#dce4ef] bg-white p-7 transition duration-300 hover:border-[#b9cbe6] hover:shadow-[0_20px_50px_rgba(7,21,45,.1)] sm:p-8">
              <Icon className="mt-1 size-7 shrink-0 text-[#1f5bbd]" aria-hidden="true" />
              <span className="flex-1">
                <span className="block font-(family-name:--font-display) text-2xl font-bold tracking-[-.02em]">{title}</span>
                <span className="mt-2 block text-base leading-7 text-[#526280]">{copy}</span>
              </span>
              <ArrowRight className="mt-2 size-5 shrink-0 text-[#1f5bbd] transition-transform group-hover:translate-x-1" aria-hidden="true" />
            </a>
          ))}
        </div>
      </section>

      <section className="home-deferred-featured mx-auto max-w-7xl px-5 pt-24 lg:px-8 lg:pt-32">
        <div className="flex flex-col justify-between gap-5 md:flex-row md:items-end"><h2 className="section-title max-w-2xl">Choose the next result you want to earn.</h2><a href="/courses" className="inline-flex min-h-11 items-center gap-2 font-bold text-[#1f5bbd]">View all mathematics courses <ArrowRight className="size-4" /></a></div>
        <Suspense fallback={<FeaturedCoursesPlaceholder />}><FeaturedCourses /></Suspense>
      </section>

      <section className="home-deferred-steps mx-auto max-w-7xl px-5 py-24 lg:px-8 lg:py-32">
        <h2 className="section-title max-w-2xl lg:max-w-xl">From registration to real progress.</h2>
        <Staircase />
      </section>

      <section className="home-deferred-cta px-5 pb-24 lg:px-8">
        <div data-play className="relative isolate mx-auto flex max-w-7xl flex-col justify-between gap-8 overflow-hidden rounded-[2rem] bg-[#ffcc66] p-8 sm:p-12 lg:flex-row lg:items-center lg:p-16">
          <svg viewBox="0 0 1200 300" preserveAspectRatio="xMaxYMax slice" aria-hidden="true" className="absolute inset-0 -z-10 h-full w-full text-[#07152d]" style={{ "--plot": "rgba(7,21,45,.16)" } as CSSProperties}>
            <path className="plot-line" pathLength={1} d="M0 280C420 275 760 250 940 160S1120 30 1200 -20" />
          </svg>
          <h2 className="max-w-2xl text-4xl font-extrabold leading-[1.08] tracking-[-.035em] text-[#07152d] sm:text-5xl">Your next mathematics breakthrough starts with one lesson.</h2>
          <a href="/register" className="inline-flex min-h-13 shrink-0 items-center justify-center gap-2 rounded-full bg-[#07152d] px-8 py-4 font-bold text-white transition hover:bg-[#0b2a5b]">Create your profile <ArrowRight className="size-4" /></a>
        </div>
      </section>
      <AmarisAssistantLauncher />
      <Footer />
    </main>
  );
}
