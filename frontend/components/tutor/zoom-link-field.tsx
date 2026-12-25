/** The one field tutors use to give a class its Zoom link. Django checks the link again. */
export function ZoomLinkField({ defaultValue, children }: { defaultValue?: string; children?: React.ReactNode }) {
  return (
    <label className="grid content-start gap-2 text-sm font-semibold text-[#263852]">
      Zoom meeting link
      <input name="zoom_join_url" type="url" required maxLength={200} placeholder="https://us05web.zoom.us/j/..." pattern="https://([A-Za-z0-9\-]+\.)*zoom\.(us|com)/.+" title="A Zoom invite link, such as https://us05web.zoom.us/j/12345678901?pwd=..." defaultValue={defaultValue} className="min-h-12 w-full min-w-0 rounded-xl border border-[#c9d5e5] bg-white px-3 font-normal" />
      <span className="text-xs font-normal leading-5 text-[#60708a]">In Zoom, make a new meeting for this class, choose Copy Invite Link and paste it here. The whole link includes the passcode, so your student can join without typing it. {children}</span>
    </label>
  );
}
