import type { StudentIdentity } from "@/lib/auth";
import { PrivateContactDetails } from "@/components/site/private-contact-details";

export function StudentContactDetails({ student, columns = false }: {
  student: Pick<StudentIdentity, "fullName" | "email" | "mobile">;
  columns?: boolean;
}) {
  return <PrivateContactDetails contact={student} columns={columns} />;
}
