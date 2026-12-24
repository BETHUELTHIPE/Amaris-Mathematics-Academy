/** A class is recorded only after this is ticked, and a parent has to agree for a learner under 18. */
export function RecordingAgreement() {
  return (
    <label className="flex min-w-0 items-start gap-3 rounded-2xl border border-[#dce4ef] bg-[#f7f9fc] p-4 text-sm leading-6 text-[#263852]">
      <input type="checkbox" name="recording" value="agreed" required className="mt-1 size-5 shrink-0" />
      <span>
        <strong>I agree to this class being recorded.</strong> I am 18 or older, or my parent or guardian agrees for me.
        Only I, my tutor and the academy&apos;s administrators can watch the video, and it is deleted after 12 months.
        If you do not want to be recorded, <a href="/contact" className="font-semibold underline">contact us</a> before you book.
      </span>
    </label>
  );
}
