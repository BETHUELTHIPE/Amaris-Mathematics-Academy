import "server-only";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { registeredBookingName, type RegisteredBookingName } from "./student-registration";

export { registeredBookingName };

/**
 * Booking identity is always taken from the authenticated Supabase account,
 * never from query parameters or client-submitted name fields.
 */
export async function getVerifiedStudentBookingName(
  expectedAccountId: string,
): Promise<RegisteredBookingName | null> {
  try {
    const supabase = await createSupabaseServerClient();
    const { data, error } = await supabase.auth.getUser();
    const user = data.user;
    if (error || !user || user.id !== expectedAccountId || !user.email_confirmed_at) return null;
    return registeredBookingName(user.user_metadata);
  } catch {
    return null; // Fail closed: checkout cannot create a hold with unverified identity.
  }
}
