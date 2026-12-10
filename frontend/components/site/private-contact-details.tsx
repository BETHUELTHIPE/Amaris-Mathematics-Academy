type Contact = { fullName: string | null; email: string; mobile: string | null };

export function PrivateContactDetails({ contact, columns = false }: { contact: Contact; columns?: boolean }) {
  const details = [
    ["Full name", contact.fullName],
    ["Email address", contact.email],
    ["Cell phone number", contact.mobile],
  ];

  return <dl className={`mt-3 grid min-w-0 gap-x-5 gap-y-3 text-sm ${columns ? "sm:grid-cols-3" : ""}`}>
    {details.map(([label, value]) => <div key={label} className="min-w-0">
      <dt className="font-semibold text-[#455775]">{label}</dt>
      <dd className="mt-1 text-[#0b2347] [overflow-wrap:anywhere]">{value || "Not on file"}</dd>
    </div>)}
  </dl>;
}
