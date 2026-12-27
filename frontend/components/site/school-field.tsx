"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import { institutionHint } from "@/lib/student-registration";

type School = { code: string; name: string; place: string };

/** Type a school's name and pick it from the official list. A name that is not on the list can stay as typed. */
export function SchoolField({ label = "School, college or university", hint = institutionHint }: { label?: string; hint?: string }) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const request = useRef<AbortController>(null);
  const timer = useRef<number>(undefined);
  const [picked, setPicked] = useState<School | null>(null);
  const [found, setFound] = useState<School[] | null>(null);
  const [active, setActive] = useState(-1);
  const open = Boolean(found?.length);

  useEffect(() => () => { window.clearTimeout(timer.current); request.current?.abort(); }, []);

  function close() {
    window.clearTimeout(timer.current);
    request.current?.abort();
    setFound(null);
    setActive(-1);
  }

  function search(text: string) {
    setPicked(null);
    close();
    // A saved draft also fills this field. Only typing opens the list.
    if (text.trim().length < 3 || document.activeElement !== input.current) return;
    timer.current = window.setTimeout(async () => {
      const controller = new AbortController();
      request.current = controller;
      const province = input.current?.form?.elements.namedItem("province");
      const query = new URLSearchParams({ q: text.trim() });
      if (province instanceof HTMLSelectElement && province.value) query.set("province", province.value);
      try {
        const response = await fetch(`/api/schools?${query}`, { signal: controller.signal });
        if (response.ok) setFound(await response.json() as School[]);
      } catch { /* The name can always be typed in full. */ }
    }, 250);
  }

  function pick(school: School) {
    if (input.current) input.current.value = school.name;
    // Let the form keep the full name in its saved draft, without starting a new search.
    input.current?.form?.dispatchEvent(new Event("change", { bubbles: true }));
    close();
    setPicked(school);
  }

  function key(event: React.KeyboardEvent) {
    if (!open || !found) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setActive((active + (event.key === "ArrowDown" ? 1 : active < 0 ? 0 : -1) + found.length) % found.length);
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      pick(found[active]);
    } else if (event.key === "Escape") close();
  }

  return <div className="relative grid content-start gap-2">
    <label htmlFor={id} className="text-sm font-semibold text-[#263852]">{label}</label>
    <Input ref={input} id={id} name="institution" required minLength={2} maxLength={120} autoComplete="off" className="h-12 bg-white"
      role="combobox" aria-autocomplete="list" aria-expanded={open} aria-controls={`${id}-list`} aria-describedby={`${id}-hint`}
      aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
      onInput={event => search(event.currentTarget.value)} onKeyDown={key} onBlur={close} />
    <input type="hidden" name="schoolCode" value={picked?.code ?? ""} />
    <ul id={`${id}-list`} role="listbox" aria-label="Schools and colleges" hidden={!open}
      className="absolute inset-x-0 top-[5.25rem] z-20 max-h-72 overflow-y-auto rounded-xl border border-[#cbd6e5] bg-white p-1 shadow-[0_18px_50px_rgba(7,21,45,.18)]">
      {found?.map((school, index) => <li key={school.code} id={`${id}-${index}`} role="option" aria-selected={index === active}
        // Keep the focus in the field, so that a tap picks the school before the list closes.
        onMouseDown={event => event.preventDefault()} onClick={() => pick(school)}
        className={`cursor-pointer rounded-lg px-3 py-2.5 text-sm text-[#0b2347] ${index === active ? "bg-[#e6eefb]" : "hover:bg-[#f1f5fb]"}`}>
        <span className="block font-semibold">{school.name}</span>
        <span className="block text-[#52617a]">{school.place}</span>
      </li>)}
    </ul>
    <span id={`${id}-hint`} role="status" className="text-xs font-normal leading-5 text-[#60708a]">
      {picked ? `Chosen: ${picked.name}, ${picked.place}.` : found?.length === 0 ? "No school found with that name. Check the spelling, or write its full name." : hint}
    </span>
  </div>;
}
