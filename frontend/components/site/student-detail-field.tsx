import { Input } from "@/components/ui/input";

type Props = { label: string; name: string; type?: string; hint?: string } & Omit<React.ComponentProps<typeof Input>, "name" | "type">;

/** One required answer on the student registration forms. */
export function StudentDetailField({ label, name, type = "text", hint, ...props }: Props) {
  return <label className="grid content-start gap-2 text-sm font-semibold text-[#263852]">{label}<Input name={name} type={type} required className="h-12 bg-white" {...props} />
    {hint && <span className="text-xs font-normal leading-5 text-[#60708a]">{hint}</span>}
  </label>;
}
