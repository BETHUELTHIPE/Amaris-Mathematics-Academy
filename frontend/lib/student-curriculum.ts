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

/**
 * What a new student may choose: Grades 8 to 12, NC(V) Levels 2 to 4, university and adult learners.
 * Grade 7 stays valid above, so that students who registered with it keep what they have.
 */
export function offeredLevels(curriculum: Curriculum): readonly string[] {
  return curriculumLevels[curriculum].filter(level => level !== "Grade 7");
}

export function offeredCurriculum(curriculum: unknown, academic_level: unknown): StudentCurriculum | null {
  const scope = studentCurriculum(curriculum, academic_level);
  return scope && offeredLevels(scope.curriculum).includes(scope.academic_level) ? scope : null;
}

/** What a school teacher may train in: everything above except adult learning. */
export const teacherScopes = (["caps", "ieb", "ncv", "university"] as const).flatMap(curriculum =>
  offeredLevels(curriculum).map(level => ({ curriculum, level })));

export function teacherCurriculum(curriculum: unknown, academic_level: unknown): StudentCurriculum | null {
  const scope = offeredCurriculum(curriculum, academic_level);
  return scope && scope.curriculum !== "adult" ? scope : null;
}

/** One grade or level a teacher teaches, such as "caps:Grade 10". backend/content/teaching.py knows the same ones. */
export type ClassKey = `${Curriculum}:${string}`;
export const classKey = (scope: StudentCurriculum): ClassKey => `${scope.curriculum}:${scope.academic_level}`;

export function classScope(key: unknown): StudentCurriculum | null {
  if (typeof key !== "string") return null;
  const split = key.indexOf(":");
  return teacherCurriculum(key.slice(0, split), key.slice(split + 1));
}

export function studentCurriculum(curriculum: unknown, academic_level: unknown): StudentCurriculum | null {
  if (typeof curriculum !== "string" || !Object.hasOwn(curriculumLevels, curriculum) ||
      typeof academic_level !== "string" || !curriculumLevels[curriculum as Curriculum].includes(academic_level)) return null;
  return { curriculum: curriculum as Curriculum, academic_level };
}

export type SchoolScope = { curriculum: "caps" | "ieb" | "ncv"; level: number };

/** The curriculum and numeric level the maths APIs use, or null outside school and NC(V) study. */
export function schoolScope(scope: StudentCurriculum | null | undefined): SchoolScope | null {
  if (!scope || (scope.curriculum !== "caps" && scope.curriculum !== "ieb" && scope.curriculum !== "ncv")) return null;
  return { curriculum: scope.curriculum, level: Number(scope.academic_level.split(" ").at(-1)) };
}

export function scopeGradeKey(scope: SchoolScope): string {
  return `${scope.curriculum === "ncv" ? "ncv-level" : "grade"}-${scope.level}`;
}

export function schoolScopeDisplay(scope: SchoolScope): string {
  return `${curriculumLabels[scope.curriculum]} · ${scope.curriculum === "ncv" ? "Level" : "Grade"} ${scope.level}`;
}

export function offersMathematicalLiteracy(scope: SchoolScope): boolean {
  return scope.curriculum === "ncv" || scope.level >= 10;
}

export function curriculumDisplay(scope: StudentCurriculum): string {
  return scope.curriculum === "university" || scope.curriculum === "adult"
    ? scope.academic_level : `${curriculumLabels[scope.curriculum]} · ${scope.academic_level}`;
}
