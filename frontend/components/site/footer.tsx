import Image from "next/image";
import { Clock3, Mail, MapPin, MessageCircle, Phone } from "lucide-react";
import { getManagedBrand, getManagedNavigation } from "@/lib/cms";
import { ShareWebsiteButton } from "@/components/site/share-website-button";

// The public frontend and Django API may be deployed on different origins.
function getDjangoAdminUrl(): string {
  for (const configuredUrl of [process.env.DJANGO_ADMIN_URL, process.env.CMS_API_URL]) {
    if (!configuredUrl) continue;
    try {
      const origin = new URL(configuredUrl);
      const localDevelopment =
        process.env.NODE_ENV !== "production" &&
        origin.protocol === "http:" &&
        (origin.hostname === "localhost" || origin.hostname === "127.0.0.1");
      if ((origin.protocol === "https:" || localDevelopment) && !origin.username && !origin.password) {
        return new URL("/admin/", origin).toString();
      }
    } catch {
      // An invalid optional environment variable must not break the public footer.
    }
  }
  return "/admin/";
}

export async function Footer() {
  const [academyBrand, links] = await Promise.all([
    getManagedBrand(),
    getManagedNavigation("footer"),
  ]);
  const djangoAdminUrl = getDjangoAdminUrl();
  return (
    <footer className="border-t border-white/10 bg-[#061126] text-white">
      <div className="mx-auto grid max-w-7xl gap-10 px-5 py-14 sm:grid-cols-2 lg:grid-cols-[1.1fr_1.25fr_1fr] lg:px-8">
        <div className="max-w-md">
          <div className="flex items-center gap-3 font-semibold">
            <Image
              src={academyBrand.logoPath}
              alt=""
              width={44}
              height={44}
              unoptimized
              className="size-11 shrink-0 rounded-xl bg-white object-contain p-1"
            />
            <span>{academyBrand.name}</span>
          </div>
          <p className="mt-5 text-sm leading-7 text-white/70">Structured mathematics courses for South African school, TVET and university students. Learn clearly, practise deliberately and track real progress.</p>
        </div>
        <div>
          <p className="text-sm font-semibold text-[#ffcc66]">Explore</p>
          <div className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 text-sm text-white/75 [&>a]:underline-offset-4 [&>a:hover]:underline">
            {links.map(({ label, url, open_in_new_tab }) => <a key={url} href={url} className="inline-flex min-h-6 items-center" target={open_in_new_tab ? "_blank" : undefined} rel={open_in_new_tab ? "noreferrer" : undefined}>{label}</a>)}
            <a href="/schools" className="inline-flex min-h-10 items-center font-semibold text-[#ffcc66] transition hover:text-white focus-visible:underline">Amaris for schools</a>
            <a href="/teachers" className="inline-flex min-h-10 items-center font-semibold text-[#ffcc66] transition hover:text-white focus-visible:underline">Training for teachers</a>
            <a href="/ai-guide" className="inline-flex min-h-10 items-center font-semibold text-[#ffcc66] transition hover:text-white focus-visible:underline">Amaris AI Guide — listen or chat</a>
            <a href="/support-our-project" className="inline-flex min-h-10 items-center font-semibold text-[#ffcc66] transition hover:text-white focus-visible:underline">Support Our Project</a>
            <a href="/documents">Documents & invoices</a>
            <div className="col-span-2 pt-2"><ShareWebsiteButton /></div>
          </div>
        </div>
        <div>
          <p className="text-sm font-semibold text-[#ffcc66]">Contact & support</p>
          <div className="mt-4 grid gap-4 text-sm text-white/65">
            <a href={academyBrand.phoneHref} className="flex items-start gap-3 transition hover:text-white"><Phone className="mt-0.5 size-4 shrink-0 text-[#ffcc66]" /><span>{academyBrand.phoneDisplay}</span></a>
            <a href={academyBrand.whatsappHref} target="_blank" rel="noreferrer" className="flex items-start gap-3 transition hover:text-white"><MessageCircle className="mt-0.5 size-4 shrink-0 text-[#ffcc66]" /><span>WhatsApp {academyBrand.whatsappDisplay}</span></a>
            <a href={academyBrand.emailHref} className="flex min-w-0 items-start gap-3 transition hover:text-white"><Mail className="mt-0.5 size-4 shrink-0 text-[#ffcc66]" /><span className="break-all">{academyBrand.email}</span></a>
            <a href={academyBrand.addressHref} target="_blank" rel="noreferrer" className="flex items-start gap-3 transition hover:text-white"><MapPin className="mt-0.5 size-4 shrink-0 text-[#ffcc66]" /><span>{academyBrand.address}</span></a>
            <span className="flex items-start gap-3"><Clock3 className="mt-0.5 size-4 shrink-0 text-[#ffcc66]" /><span>{academyBrand.hours}</span></span>
            <a href="/contact" className="mt-1 inline-flex w-fit rounded-full border border-white/20 px-4 py-2 font-semibold text-white transition hover:bg-white/10">Send an enquiry</a>
          </div>
        </div>
      </div>
      <div className="border-t border-white/10 px-5 py-5 text-xs text-white/65"><div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-3 sm:flex-row"><span>© {new Date().getFullYear()} Amaris Mathematics Academy. Mathematics, taught with clarity.</span><span className="flex flex-wrap gap-5"><a href="/terms" className="hover:text-white">Student terms</a><a href="/privacy" className="hover:text-white">Privacy</a><a href="/payment-policy" className="hover:text-white">Payment policy</a><a href="/working-policy" className="hover:text-white">How we work</a><a href={djangoAdminUrl} target="_blank" rel="noopener noreferrer" aria-label="AMARIS ADMIN (opens in a new tab)" className="hover:text-white focus-visible:underline">AMARIS ADMIN</a></span></div></div>
    </footer>
  );
}
