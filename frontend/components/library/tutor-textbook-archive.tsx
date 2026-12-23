import { BookOpen, Download } from "lucide-react";
import type { ArchivedTutorTextbook } from "@/lib/library-api";

const button = "inline-flex min-h-11 items-center gap-2 rounded-lg border border-[#cbd7e7] px-3 text-sm font-semibold text-[#0b2a5b] hover:bg-[#edf4ff]";

export function TutorTextbookArchive({ books }: { books: ArchivedTutorTextbook[] }) {
  if (!books.length) return null;
  const grades = [...new Set(books.map(book => book.grade))].sort((a, b) => a - b);
  return <section aria-labelledby="tutor-textbooks" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-5 sm:p-7">
    <header>
      <h2 id="tutor-textbooks" className="text-xl font-semibold text-[#0b2a5b]">Siyavula textbooks</h2>
      <p className="mt-2 text-sm leading-6 text-[#465e7d]">{books.length} learner editions. Open PDFs in a new tab or download an EPUB for your ebook reader. These copies are unchanged from <a className="font-semibold underline" href="https://www.siyavula.com/read" target="_blank" rel="noreferrer">Siyavula</a>.</p>
    </header>
    {grades.map(grade => {
      const editions = books.filter(book => book.grade === grade);
      return <details key={grade} className="rounded-xl border border-[#dce4ef] px-4">
        <summary className="min-h-11 cursor-pointer py-3 font-semibold text-[#0b2a5b]">Grade {grade} <span className="ml-1 text-sm font-normal text-[#465e7d]">({editions.length})</span></summary>
        <ul className="divide-y divide-[#dce4ef]">
          {editions.map(book => {
            const url = `/api/library/${book.id}/download?role=tutor`;
            return <li key={book.id} className="flex min-w-0 flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="break-words text-sm font-semibold text-[#0b2a5b]">{book.title}</p>
                <p className="mt-1 text-xs text-[#465e7d]">{book.language === "en" ? "English" : "Afrikaans"} · {book.format.toUpperCase()} · {(book.bytes / (1024 * 1024)).toFixed(1)} MB · <a href={book.license_url} target="_blank" rel="noreferrer" className="underline">{book.license}</a></p>
              </div>
              <div className="flex flex-wrap gap-2">
                {book.format === "pdf" && <a href={url + "&view=inline"} target="_blank" rel="noreferrer" className={button}><BookOpen aria-hidden="true" className="size-4" />Open PDF<span className="sr-only">: {book.title} (opens in a new tab)</span></a>}
                <a href={url} className={button}><Download aria-hidden="true" className="size-4" />Download<span className="sr-only">: {book.title}</span></a>
              </div>
            </li>;
          })}
        </ul>
      </details>;
    })}
  </section>;
}
