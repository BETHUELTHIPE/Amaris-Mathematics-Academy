"use client";

import { useEffect, useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import { classKey, curriculumLabels, teacherScopes } from "@/lib/student-curriculum";
import { teachingSubjects } from "@/lib/student-registration";

const programmes = (["caps", "ieb", "ncv", "university"] as const).map(curriculum => ({
  curriculum, levels: teacherScopes.filter(scope => scope.curriculum === curriculum).map(scope => scope.level),
}));

function Pill({ name, value, label, checked, onChange }: { name: string; value: string; label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return <label className="relative inline-flex min-h-11 cursor-pointer items-center rounded-full border border-[#c9d5e5] bg-white px-4 text-sm font-semibold text-[#263852] hover:border-[#1f5bbd] has-checked:border-[#0b2a5b] has-checked:bg-[#0b2a5b] has-checked:text-white has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-[#1f5bbd]">
    <input type="checkbox" name={name} value={value} checked={checked} onChange={event => onChange(event.target.checked)} className="absolute inset-0 size-full cursor-pointer opacity-0" />
    {label}
  </label>;
}

/** The browser stops the form at the first box of a group while the group has no answer. */
function useAnswer(answered: boolean, message: string) {
  const group = useRef<HTMLFieldSetElement>(null);
  useEffect(() => {
    group.current?.querySelector("input")?.setCustomValidity(answered ? "" : message);
  }, [answered, message]);
  return group;
}

const toggle = (list: string[], value: string, on: boolean) => on ? [...list, value] : list.filter(item => item !== value);

/** The grades and subjects a school teacher teaches. They may tick as many as they have. */
export function TeachingFields({ grades = [], subjects = [] }: { grades?: string[]; subjects?: string[] }) {
  const listed = (name: string) => (teachingSubjects as readonly string[]).includes(name);
  const [chosen, setChosen] = useState(grades);
  const [taught, setTaught] = useState(subjects.filter(listed));
  const [other, setOther] = useState(subjects.filter(name => !listed(name)).join(", "));
  const gradeGroup = useAnswer(chosen.length > 0, "Choose at least one grade or level that you teach.");
  const subjectGroup = useAnswer(taught.length > 0 || other.trim().length > 1, "Choose at least one subject, or write yours below.");

  return <>
    <fieldset ref={gradeGroup} className="min-w-0">
      <legend className="text-sm font-semibold text-[#263852]">Grades or levels you teach</legend>
      <p className="mt-1 text-xs leading-5 text-[#60708a]">Tick every class you have. You can change this at any time.</p>
      <div className="mt-3 grid gap-4">
        {programmes.map(({ curriculum, levels }) => <div key={curriculum} role="group" aria-label={curriculumLabels[curriculum]} className="grid gap-2 sm:grid-cols-[5.5rem_1fr]">
          <span className="text-sm font-semibold text-[#52617a] sm:pt-3">{curriculumLabels[curriculum]}</span>
          <div className="flex min-w-0 flex-wrap gap-2">
            {levels.map(level => {
              const key = classKey({ curriculum, academic_level: level });
              return <Pill key={key} name="teachingGrade" value={key} label={level.replace("NCV ", "")}
                checked={chosen.includes(key)} onChange={on => setChosen(list => toggle(list, key, on))} />;
            })}
          </div>
        </div>)}
      </div>
    </fieldset>
    <fieldset ref={subjectGroup} className="min-w-0">
      <legend className="text-sm font-semibold text-[#263852]">Subjects you teach</legend>
      <div className="mt-3 flex flex-wrap gap-2">
        {teachingSubjects.map(name => <Pill key={name} name="teachingSubject" value={name} label={name}
          checked={taught.includes(name)} onChange={on => setTaught(list => toggle(list, name, on))} />)}
      </div>
      <label className="mt-4 grid gap-2 text-sm font-semibold text-[#263852]">Other subjects, if you have any
        <Input name="otherSubjects" value={other} onChange={event => setOther(event.target.value)} maxLength={200} autoComplete="off" placeholder="Accounting, Life Sciences" className="h-12 bg-white font-normal" />
      </label>
      <p className="mt-2 text-xs leading-5 text-[#60708a]">Our training covers Mathematics and Mathematical Literacy. Your other subjects help tutors choose examples that fit your lessons.</p>
    </fieldset>
  </>;
}
