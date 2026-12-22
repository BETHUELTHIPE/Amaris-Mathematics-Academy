export const curriculumLabels = {
  caps: "CAPS",
  ieb: "IEB",
  ncv: "NC(V)",
  university: "University",
  adult: "Adult learning",
} as const;

export type Curriculum = keyof typeof curriculumLabels;
export type StudentCurriculum = { curriculum: Curriculum; academic_level: string };

const schoolGrades = ["Grade 7", "Grade 8", "Grade 9", "Grade 10", "Grade 11", "Grade 12"] as const;
export const curriculumLevels: Record<Curriculum, readonly string[]> = {
  caps: schoolGrades, ieb: schoolGrades,
  ncv: ["NCV Level 2", "NCV Level 3", "NCV Level 4"],
  university: ["University"], adult: ["Adult learner"],
};

export function studentCurriculum(curriculum: unknown, academic_level: unknown): StudentCurriculum | null {
  if (typeof curriculum !== "string" || !Object.hasOwn(curriculumLevels, curriculum) ||
      typeof academic_level !== "string" || !curriculumLevels[curriculum as Curriculum].includes(academic_level)) return null;
  return { curriculum: curriculum as Curriculum, academic_level };
}

export function curriculumDisplay(scope: StudentCurriculum): string {
  return scope.curriculum === "university" || scope.curriculum === "adult"
    ? scope.academic_level : `${curriculumLabels[scope.curriculum]} · ${scope.academic_level}`;
}
