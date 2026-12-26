"use client";

import { useState } from "react";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { curriculumLabels, curriculumLevels, offeredLevels, type Curriculum } from "@/lib/student-curriculum";

export function StudentCurriculumFields({
  levelField = "academicLevel", allowedScopes,
}: { levelField?: string; allowedScopes?: readonly { curriculum: string; level: string }[] }) {
  const [curriculum, setCurriculum] = useState<Curriculum | "">("");
  const levelLabel = curriculum === "ncv" ? "NC(V) level"
    : curriculum === "caps" || curriculum === "ieb" ? "Grade" : "Academic level";

  return <div className="grid gap-5 sm:grid-cols-2">
    <label className="grid gap-2 text-sm font-semibold text-[#263852]">Curriculum
      <NativeSelect name="curriculum" required value={curriculum}
        onChange={e => setCurriculum(e.target.value as Curriculum | "")} className="h-12 w-full bg-white">
        <NativeSelectOption value="">Select curriculum</NativeSelectOption>
        {Object.entries(curriculumLabels).filter(([value]) => !allowedScopes || allowedScopes.some(scope => scope.curriculum === value)).map(([value, label]) => <NativeSelectOption key={value} value={value}>{label}</NativeSelectOption>)}
      </NativeSelect>
    </label>
    <label className="grid gap-2 text-sm font-semibold text-[#263852]">{levelLabel}
      <NativeSelect key={curriculum} name={levelField} required disabled={!curriculum}
        defaultValue="" className="h-12 w-full bg-white">
        <NativeSelectOption value="">{curriculum ? "Select " + levelLabel.toLowerCase() : "Select a curriculum first"}</NativeSelectOption>
        {curriculum && (allowedScopes ? curriculumLevels[curriculum] : offeredLevels(curriculum)).filter(level => !allowedScopes || allowedScopes.some(scope => scope.curriculum === curriculum && scope.level === level)).map(level => <NativeSelectOption key={level} value={level}>{level}</NativeSelectOption>)}
      </NativeSelect>
    </label>
  </div>;
}
