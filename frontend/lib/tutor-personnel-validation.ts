export type PersonnelKind = "contract" | "leave" | "resignation";
export type PersonnelField = "signed_name" | "consent" | "start_date" | "end_date" | "body";
export type PersonnelErrors = Partial<Record<PersonnelField, string>>;

export function readPersonnelValues(form: FormData) {
  const read = (key: string) => {
    const value = form.get(key);
    return typeof value === "string" ? value.trim() : "";
  };
  return {
    signed_name: read("signed_name").replace(/\s+/g, " "),
    consent: form.get("consent") === "on",
    start_date: read("start_date"),
    end_date: read("end_date"),
    body: read("body"),
  };
}

export function personnelToday(now = new Date()): string {
  const fields = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Africa/Johannesburg", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(now);
  return ["year", "month", "day"].map(type => fields.find(part => part.type === type)?.value).join("-");
}

function validDay(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

export function personnelErrors(kind: PersonnelKind, form: FormData, today = personnelToday()): PersonnelErrors {
  const input = readPersonnelValues(form);
  const errors: PersonnelErrors = {};
  if (kind !== "contract") {
    const label = kind === "leave" ? "start date" : "effective date";
    if (!validDay(input.start_date)) errors.start_date = `Enter a valid ${label}.`;
    else if (input.start_date < today) errors.start_date = `The ${label} must be today or later.`;
    if (kind === "leave") {
      if (!validDay(input.end_date)) errors.end_date = "Enter a valid end date.";
      else if (validDay(input.start_date) && input.end_date < input.start_date) {
        errors.end_date = "The end date cannot be before the start date.";
      }
    }
    const detailsLength = [...input.body].length;
    if (detailsLength < 5) errors.body = "Enter at least 5 characters of request details.";
    else if (detailsLength > 2000) errors.body = "Keep the request details under 2,001 characters.";
  }
  if ((input.signed_name.match(/\p{L}/gu) ?? []).length < 2) {
    errors.signed_name = "Type your full name as your signature.";
  } else if ([...input.signed_name].length > 160) {
    errors.signed_name = "Keep your signature to 160 characters or fewer.";
  }
  if (!input.consent) errors.consent = "Tick the box to confirm that you reviewed this form.";
  return errors;
}
