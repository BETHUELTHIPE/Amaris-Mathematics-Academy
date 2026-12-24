"use client";

import { startTransition, useActionState, useEffect, useRef, useState, type FormEvent } from "react";
import { LoaderCircle, Moon, Send, Sun } from "lucide-react";
import { RecordingAgreement } from "@/components/site/recording-agreement";
import { requestLiveClassAction } from "./actions";
import { initialLiveClassRequestState } from "./state";

type Props = {
  tutors: { id: number; name: string }[];
  programme: string;
  subject: string;
  level: string;
  topic: string;
  attempt: string;
  firstDate: string;
  lastDate: string;
  initialDate: string;
  initialTime: string;
  initialHours: number;
  recorded: boolean;
};

const halfHours = Array.from({ length: 48 }, (_, index) =>
  `${String(Math.floor(index / 2)).padStart(2, "0")}:${index % 2 ? "30" : "00"}`);
const isDay = (time: string) => time >= "06:00" && time < "18:00";
const dayTimes = halfHours.filter(isDay);
const nightTimes = [...halfHours.filter((time) => time >= "18:00"), ...halfHours.filter((time) => time < "06:00")];

const zone = "Africa/Johannesburg";
const suggestionLabel = new Intl.DateTimeFormat("en-ZA", {
  weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: zone,
});
const localParts = new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short", timeZone: zone });

export function LiveClassRequestForm(props: Props) {
  const [state, action, pending] = useActionState(requestLiveClassAction, initialLiveClassRequestState);
  const [tutor, setTutor] = useState("");
  const [date, setDate] = useState(props.initialDate);
  const [time, setTime] = useState(halfHours.includes(props.initialTime) ? props.initialTime : "");
  const [hours, setHours] = useState(String(props.initialHours));
  const alert = useRef<HTMLDivElement>(null);
  const inputClass = "min-h-12 w-full min-w-0 rounded-xl border border-[#c9d5e5] bg-white px-4 font-normal";
  const choiceClass = "inline-flex min-h-11 items-center gap-2 rounded-full border border-[#b37a10] bg-white px-4 py-2 font-semibold text-[#5e420f] hover:bg-[#fff1cf] disabled:opacity-60";

  useEffect(() => { if (state.error) alert.current?.focus(); }, [state]);

  // React clears a form after its action runs. Keep the student's choices when the tutor is busy.
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitter = (event.nativeEvent as SubmitEvent).submitter;
    const data = new FormData(event.currentTarget, submitter);
    startTransition(() => action(data));
  }

  return (
    <form action={action} onSubmit={submit} className="mt-5 grid gap-5 rounded-3xl border border-[#dce4ef] bg-white p-6 sm:grid-cols-2 sm:p-8">
      {(["programme", "subject", "level", "topic", "attempt"] as const).map((name) => (
        <input key={name} type="hidden" name={name} value={props[name]} />
      ))}

      {state.error && (
        <div ref={alert} role="alert" tabIndex={-1} className="rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm leading-7 text-[#765314] sm:col-span-2">
          <p className="font-semibold">{state.error}</p>
          {state.suggestedTimes.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {state.suggestedTimes.map((value) => {
                const [nextDate, nextTime] = localParts.format(new Date(value)).split(" ");
                const Icon = isDay(nextTime) ? Sun : Moon;
                return (
                  <button key={value} type="submit" name="pick_time" value={value} disabled={pending} formNoValidate
                    onClick={() => { setDate(nextDate); setTime(nextTime); }} className={choiceClass}>
                    <Icon aria-hidden="true" className="size-4" /> Book {suggestionLabel.format(new Date(value))}
                    <span className="font-normal">({isDay(nextTime) ? "day" : "night"})</span>
                  </button>
                );
              })}
            </div>
          )}
          {state.freeTutors.length > 0 && (
            <>
              <p className="mt-4 font-semibold">Or keep your time with another tutor:</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {state.freeTutors.map((item) => (
                  <button key={item.id} type="submit" name="pick_tutor" value={item.id} disabled={pending}
                    onClick={() => setTutor(String(item.id))} className={choiceClass}>
                    Book {item.name}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      <label className="grid min-w-0 gap-2 text-sm font-semibold">Tutor
        <select name="tutor" value={tutor} onChange={(event) => setTutor(event.target.value)} className={inputClass}>
          <option value="">Any tutor who is free</option>
          {props.tutors.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <label className="grid min-w-0 gap-2 text-sm font-semibold">How long
        <select name="hours" value={hours} onChange={(event) => setHours(event.target.value)} className={inputClass}>
          {Array.from({ length: 24 }, (_, index) => index + 1).map((value) => (
            <option key={value} value={value}>{value === 1 ? "1 hour" : `${value} hours`} · R{value * 250}</option>
          ))}
        </select>
      </label>
      <label className="grid min-w-0 gap-2 text-sm font-semibold">Day
        <input type="date" name="date" required min={props.firstDate} max={props.lastDate} value={date} onChange={(event) => setDate(event.target.value)} className={inputClass} />
      </label>
      <label className="grid min-w-0 gap-2 text-sm font-semibold">Start time (South Africa)
        <select name="time" required value={time} onChange={(event) => setTime(event.target.value)} className={inputClass}>
          <option value="">Choose a time</option>
          <optgroup label="Day">{dayTimes.map((value) => <option key={value} value={value}>{value}</option>)}</optgroup>
          <optgroup label="Night">{nightTimes.map((value) => <option key={value} value={value}>{value}</option>)}</optgroup>
        </select>
      </label>

      {props.recorded && <div className="sm:col-span-2"><RecordingAgreement /></div>}

      <div className="sm:col-span-2">
        <button type="submit" disabled={pending} className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-7 py-3 font-bold text-white disabled:opacity-70 sm:w-auto">
          {pending ? <><LoaderCircle aria-hidden="true" className="size-4 animate-spin" /> Sending your booking…</> : <>Book this tutor <Send aria-hidden="true" className="size-4" /></>}
        </button>
        <p className="mt-3 text-sm leading-6 text-[#60708a]">Your tutor gets an email straight away and has up to 24 hours to accept or decline. You pay only after they accept.</p>
      </div>
    </form>
  );
}
