import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ArrowRight, CheckCircle2, Clock3, Download, Save } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { getProtectedLesson } from "@/lib/student-api";
import { saveLessonProgressAction } from "@/app/learn/actions";

export const dynamic = "force-dynamic";
export const metadata = { title: "Lesson", robots: { index: false, follow: false } };

export default async function LessonPage({
  params,
  searchParams,
}: {
  params: Promise<{ courseSlug: string; lessonSlug: string }>;
  searchParams: Promise<{ t?: string }>;
}) {
  await requireVerifiedStudent("/dashboard");
  const { courseSlug, lessonSlug } = await params;
  const query = await searchParams;
  let data: Awaited<ReturnType<typeof getProtectedLesson>>;
  try {
    data = await getProtectedLesson(courseSlug, lessonSlug);
  } catch {
    notFound();
  }

  // The saved position belongs to the last lesson the student opened, not to every lesson.
  const savedPosition = data.resume.last_lesson?.slug === lessonSlug ? data.resume.last_position_seconds : 0;
  const requestedPosition = Math.max(0, Number(query.t ?? savedPosition) || 0);
  const lessons = data.lessons ?? [];
  const files = data.files ?? [];
  const lessonHref = (slug: string) => `/learn/${encodeURIComponent(courseSlug)}/${encodeURIComponent(slug)}`;
  const position = lessons.findIndex((lesson) => lesson.slug === lessonSlug);
  const previous = lessons[position - 1];
  const next = position >= 0 ? lessons[position + 1] : undefined;
  // Progress is how far through the course's lessons the student has got.
  const progress = data.resume.progress_percent;
  const progressWhenDone = position >= 0 ? Math.round(((position + 1) / lessons.length) * 100) : progress;
  const done = progress > 0 && progress >= progressWhenDone;
  const minutes = Math.floor(requestedPosition / 60);
  const seconds = requestedPosition % 60;

  return <main className="min-h-screen min-w-0 bg-[#f5f7fb]"><Header />
    <section id="lesson-content" className="mx-auto max-w-5xl min-w-0 px-4 py-8 sm:px-5 sm:py-12 lg:px-8 lg:py-16">
      <Link href="/dashboard" className="inline-flex min-h-11 items-center gap-2 rounded-lg text-sm font-semibold text-[#1f5bbd] hover:underline"><ArrowLeft className="size-4" />Student dashboard</Link>
      <div className="mt-5 min-w-0 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:mt-8 sm:p-10">
        <p className="eyebrow break-words [overflow-wrap:anywhere]">{data.course_title} · {data.lesson.module}</p>
        <h1 className="mt-4 text-3xl font-semibold leading-tight tracking-[-.04em] [overflow-wrap:anywhere] sm:text-4xl">{data.lesson.title}</h1>
        {data.lesson.summary && <p className="mt-4 break-words text-base leading-7 text-[#60708a] sm:text-lg sm:leading-8">{data.lesson.summary}</p>}
        <div className="mt-5 inline-flex max-w-full flex-wrap items-center gap-2 rounded-2xl bg-[#edf3ff] px-4 py-2 text-sm font-semibold text-[#1f5bbd]"><Clock3 className="size-4" />Resume position {minutes}:{String(seconds).padStart(2, "0")}</div>
        {data.lesson.video?.provider === "youtube" && data.lesson.video.youtube_video_id && (
          <div className="mt-8 aspect-video w-full min-w-0 overflow-hidden rounded-2xl bg-black">
            <iframe
              title={data.lesson.title}
              loading="lazy"
              referrerPolicy="strict-origin-when-cross-origin"
              className="h-full w-full"
              src={`https://www.youtube-nocookie.com/embed/${data.lesson.video.youtube_video_id}?start=${requestedPosition}`}
              allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture"
              allowFullScreen
            />
          </div>
        )}
        {data.lesson.video?.provider === "vimeo" && data.lesson.video.playback_url && (
          <div className="mt-8 aspect-video w-full overflow-hidden rounded-2xl bg-black">
            <iframe
              title={data.lesson.title}
              loading="lazy"
              referrerPolicy="strict-origin-when-cross-origin"
              className="h-full w-full"
              src={`${data.lesson.video.playback_url}#t=${requestedPosition}s`}
              allow="fullscreen; picture-in-picture"
              allowFullScreen
            />
          </div>
        )}
        {data.lesson.video?.provider === "s3" && data.lesson.video.playback_url && (
          <video
            aria-label={data.lesson.title}
            className="mt-8 aspect-video w-full rounded-2xl bg-black"
            src={`${data.lesson.video.playback_url}#t=${requestedPosition}`}
            controls
            playsInline
            preload="metadata"
          />
        )}
        <article className="prose prose-slate mt-8 max-w-none break-words whitespace-pre-wrap [overflow-wrap:anywhere]">{data.lesson.lesson_body || (data.lesson.video || files.length ? "" : "Lesson content is being prepared.")}</article>
        {files.length > 0 && (
          <section aria-labelledby="lesson-files" className="mt-8">
            <h2 id="lesson-files" className="text-xl font-semibold">Files to download</h2>
            <ul className="mt-3 grid gap-2">
              {files.map((file) => (
                <li key={file.id}>
                  <a href={`/api/course-files/${file.id}`} className="flex min-h-11 items-center gap-3 rounded-xl border border-[#dce4ef] px-4 py-3 font-semibold text-[#1f5bbd] hover:underline">
                    <Download aria-hidden="true" className="size-4 shrink-0" />
                    <span className="min-w-0 [overflow-wrap:anywhere]">{file.title} <span className="font-normal text-[#52647c]">({file.type})</span></span>
                  </a>
                </li>
              ))}
            </ul>
          </section>
        )}
        <form action={saveLessonProgressAction} className="mt-8 flex flex-wrap items-center gap-3">
          <input type="hidden" name="courseSlug" value={courseSlug} />
          <input type="hidden" name="lessonSlug" value={lessonSlug} />
          <input type="hidden" name="positionSeconds" value={requestedPosition} />
          <input type="hidden" name="progressPercent" value={progress} />
          <input type="hidden" name="progressWhenDone" value={progressWhenDone} />
          <input type="hidden" name="nextLessonSlug" value={next?.slug ?? ""} />
          <button type="submit" name="done" value="1" className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white sm:w-auto"><CheckCircle2 aria-hidden="true" className="size-4" />{next ? "Lesson done, go to the next one" : "Lesson done"}</button>
          <button type="submit" className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full border border-[#bfd0e8] px-6 py-3 font-bold text-[#194f95] sm:w-auto"><Save aria-hidden="true" className="size-4" />Save my place</button>
          <p className="w-full text-sm text-[#52647c]">{done ? "You have done this lesson. " : ""}Course progress: {progress}%</p>
        </form>
        {(previous || next) && (
          <nav aria-label="Previous and next lesson" className="mt-6 flex flex-wrap justify-between gap-3 text-sm font-semibold text-[#1f5bbd]">
            {previous ? <Link href={lessonHref(previous.slug)} prefetch={false} className="inline-flex min-h-11 items-center gap-2 hover:underline"><ArrowLeft aria-hidden="true" className="size-4 shrink-0" />{previous.title}</Link> : <span />}
            {next && <Link href={lessonHref(next.slug)} prefetch={false} className="inline-flex min-h-11 items-center gap-2 hover:underline">{next.title}<ArrowRight aria-hidden="true" className="size-4 shrink-0" /></Link>}
          </nav>
        )}
      </div>
      {lessons.length > 1 && (
        <nav aria-labelledby="course-lessons" className="mt-6 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-8">
          <h2 id="course-lessons" className="text-xl font-semibold">All lessons in this course</h2>
          <ol className="mt-3">
            {lessons.map((lesson, index) => (
              <li key={lesson.slug}>
                {lesson.module_title !== lessons[index - 1]?.module_title && <h3 className="mt-4 text-sm font-bold text-[#52647c] [overflow-wrap:anywhere]">{lesson.module_title}</h3>}
                <Link href={lessonHref(lesson.slug)} prefetch={false} aria-current={lesson.slug === lessonSlug ? "page" : undefined} className="flex min-h-11 items-center justify-between gap-3 rounded-lg px-3 py-2 text-[#1f5bbd] hover:underline aria-[current=page]:bg-[#edf3ff] aria-[current=page]:font-bold">
                  <span className="min-w-0 [overflow-wrap:anywhere]">{lesson.title}</span>
                  {lesson.duration_minutes > 0 && <span className="shrink-0 text-sm font-normal text-[#52647c]">{lesson.duration_minutes} min</span>}
                </Link>
              </li>
            ))}
          </ol>
        </nav>
      )}
    </section><Footer /></main>;
}
