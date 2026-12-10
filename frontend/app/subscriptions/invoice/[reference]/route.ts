import { isSubscriptionReference, subscriptionRequest } from "@/lib/subscription-api";
import { privateHeaders } from "@/lib/subscription-form.server";

export async function GET(_request: Request, { params }: { params: Promise<{ reference: string }> }) {
  const { reference } = await params;
  if (!isSubscriptionReference(reference)) return new Response(null, { status: 404, headers: privateHeaders });
  const result = await subscriptionRequest(`${reference}/invoice/`, {}, true);
  if (!result.ok || !result.headers.get("content-type")?.startsWith("application/pdf")) {
    return new Response(null, { status: result.status === 404 ? 404 : 503, headers: privateHeaders });
  }
  return new Response(result.body, {
    headers: { ...privateHeaders, "Content-Type": "application/pdf", "Content-Disposition": `attachment; filename="INV-${reference}.pdf"` },
  });
}
