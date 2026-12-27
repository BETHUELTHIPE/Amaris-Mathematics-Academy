import type { StudentIdentity } from "@/lib/auth";

type Contact = Pick<StudentIdentity, "fullName" | "email" | "mobile">;

export function StudentContactDetails({ student, number, teacher = false, columns = false }: { student: Contact; number: string | null; teacher?: boolean; columns?: boolean }) {
  const details = [
    [teacher ? "Teacher number" : "Student number", number ?? "Not available right now"],
    ["Full name", student.fullName],
    ["Email address", student.email],
    ["Cell phone number", student.mobile],
  ];

  return <dl className={`mt-3 grid min-w-0 gap-x-5 gap-y-3 text-sm ${columns ? "sm:grid-cols-2 xl:grid-cols-4" : ""}`}>
    {details.map(([label, value]) => <div key={label} className="min-w-0">
      <dt className="font-semibold text-[#455775]">{label}</dt>
      <dd className="mt-1 text-[#0b2347] [overflow-wrap:anywhere]">{value || "Not on file"}</dd>
    </div>)}
  </dl>;
}
