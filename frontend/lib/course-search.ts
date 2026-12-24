import type { Course } from "@/lib/courses";

type Searchable = Pick<Course, "title" | "description" | "curriculum" | "level">;

const programmeNames: Record<string, string> = { "Higher Education": "University", NATED: "TVET", "NC(V)": "TVET", NCV: "TVET" };

/** The filter buttons a course belongs under: "CAPS / IEB" counts as both. */
export function courseProgrammes({ curriculum }: Pick<Course, "curriculum">): string[] {
  return curriculum.split("/").map((part) => part.trim()).filter(Boolean).map((part) => programmeNames[part] ?? part);
}

export function sorted(values: string[]): string[] {
  return [...new Set(values)].sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
}

/** Courses that match the chosen programme and level and contain every word searched for. */
export function filterCourses<T extends Searchable>(
  courses: T[],
  { query, programme, level }: { query: string; programme: string; level: string },
): T[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return courses.filter((course) => {
    const text = `${course.title} ${course.description} ${course.curriculum} ${course.level}`.toLowerCase();
    return (programme === "All" || courseProgrammes(course).includes(programme))
      && (!level || course.level === level)
      && words.every((word) => text.includes(word));
  });
}
