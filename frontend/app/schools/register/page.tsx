import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { registerSchoolPerson } from "@/app/schools/actions";
import { Footer } from "@/components/site/footer";
import { GoogleAuthButton } from "@/components/site/google-auth-button";
import { Header } from "@/components/site/header";
import { getStudentIdentity } from "@/lib/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Create a school sign-in", robots: { index: false, follow: true } };

export default async function SchoolRegisterPage({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  if ((await getStudentIdentity())?.emailVerified) redirect("/school");
  const { error } = await searchParams;
  return <main className="graph-page min-h-screen bg-[#f5f7fb]"><Header /><section className="mx-auto max-w-xl px-5 py-14">
    <div className="rounded-3xl border border-[#dce4ef] bg-white p-7 sm:p-10">
      <h1 className="text-4xl font-semibold tracking-tight">Create your school sign-in</h1>
      <p className="mt-4 leading-7 text-[#526781]">For principals and teachers. Next, you choose your school. Already have an Amaris account? <Link href="/login?next=/school" className="font-bold text-[#1f5bbd] underline">Sign in</Link>.</p>
      {error && <p role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-red-900">{error}</p>}
      <GoogleAuthButton label="Continue with Google" next="/school" divider="or use your email" />
      <form action={registerSchoolPerson} className="mt-7 grid gap-5">
        <Field name="firstName" label="First name" autoComplete="given-name" minLength={2} maxLength={80} />
        <Field name="lastName" label="Last name" autoComplete="family-name" minLength={2} maxLength={80} />
        <Field name="email" label="Work email address" type="email" autoComplete="email" />
        <Field name="password" label="Password" type="password" autoComplete="new-password" minLength={12} maxLength={72} />
        <Field name="confirmPassword" label="Type the password again" type="password" autoComplete="new-password" minLength={12} maxLength={72} />
        <p className="text-sm leading-6 text-[#526781]">Use at least 12 characters, with a capital letter, a small letter, a number and a symbol.</p>
        <label className="flex gap-3 text-sm leading-6"><input name="terms" type="checkbox" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" /><span>I agree to the <Link href="/terms" className="underline">Terms</Link> and <Link href="/privacy" className="underline">Privacy Policy</Link>.</span></label>
        <button className="min-h-12 rounded-full bg-[#0b2a5b] p-3 font-bold text-white hover:bg-[#123d79]">Create my sign-in</button>
      </form>
    </div></section><Footer /></main>;
}

function Field({ name, label, ...props }: { name: string; label: string } & React.ComponentProps<"input">) {
  return <label className="grid gap-2 text-sm font-semibold">{label}<input {...props} name={name} required className="min-h-12 rounded-xl border border-[#cbd6e5] px-4 font-normal" /></label>;
}
