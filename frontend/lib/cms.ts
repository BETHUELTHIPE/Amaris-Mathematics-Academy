import { cache } from "react";
import { academyBrand, type AcademyBrand } from "@/lib/brand";
import { courses, type Course } from "@/lib/courses";
import { prepareAnnouncements } from "@/lib/announcements";

type CmsNavigationItem = {
  label: string;
  url: string;
  location: "header" | "footer" | "both";
  order: number;
  open_in_new_tab: boolean;
};

type CmsSettings = {
  site_name: string;
  short_name: string;
  managing_director: string;
  logo_url: string | null;
  phone: string;
  email: string;
  address: string;
  business_hours: string;
  website_url: string;
};

type CmsCourse = {
  slug: string;
  title: string;
  curriculum: string;
  academic_level: string;
  price: string;
  short_description: string;
  description?: string;
  outcomes?: string[];
  estimated_hours: number;
  featured: boolean;
  lesson_count: number;
  modules?: Array<{ title: string }>;
};

type Paginated<T> = { count: number; results: T[] };
type CmsBootstrap = {
  settings: CmsSettings | null;
  navigation: CmsNavigationItem[];
};

const cmsBaseUrl = process.env.CMS_API_URL?.replace(/\/$/, "");

async function cmsFetch<T>(
  path: string,
  freshness: RequestInit = { next: { revalidate: 60 } } as RequestInit,
): Promise<T | null> {
  if (!cmsBaseUrl) return null;
  try {
    const response = await fetch(`${cmsBaseUrl}${path}`, {
      headers: { Accept: "application/json" },
      ...freshness,
      signal: AbortSignal.timeout(4_000),
    });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}

const getManagedBootstrap = cache(async (): Promise<CmsBootstrap | null> =>
  cmsFetch<CmsBootstrap>("/bootstrap/"),
);

function phoneHref(phone: string): string {
  return `tel:${phone.replace(/(?!^\+)\D/g, "")}`;
}

export const getManagedBrand = cache(async (): Promise<AcademyBrand> => {
  const settings = (await getManagedBootstrap())?.settings;
  if (!settings) return academyBrand;
  const addressQuery = encodeURIComponent(settings.address);
  let website = settings.website_url;
  try {
    website = new URL(settings.website_url).hostname;
  } catch {
    // Preserve the configured display value when the URL is incomplete.
  }
  return {
    name: settings.site_name,
    shortName: settings.short_name,
    managingDirector: settings.managing_director,
    phoneDisplay: settings.phone,
    phoneHref: phoneHref(settings.phone),
    whatsappDisplay: academyBrand.whatsappDisplay,
    whatsappHref: academyBrand.whatsappHref,
    email: settings.email,
    emailHref: `mailto:${settings.email}`,
    address: settings.address,
    addressShort: settings.address,
    addressHref: `https://maps.google.com/?q=${addressQuery}`,
    hours: settings.business_hours,
    website,
    websiteHref: settings.website_url,
    logoPath: settings.logo_url || academyBrand.logoPath,
  };
});

const requiredPublicNavigation: CmsNavigationItem[] = [
  { label: "Courses", url: "/courses", location: "both", order: 10, open_in_new_tab: false },
  { label: "How it works", url: "/how-it-works", location: "both", order: 20, open_in_new_tab: false },
  { label: "Pricing", url: "/pricing", location: "both", order: 30, open_in_new_tab: false },
  { label: "Matric Upgrades", url: "/matric-upgrades", location: "both", order: 35, open_in_new_tab: false },
  { label: "AI Software Developer", url: "/ai-software-developer", location: "both", order: 36, open_in_new_tab: false },
  { label: "About", url: "/about", location: "both", order: 40, open_in_new_tab: false },
  { label: "Announcements", url: "/announcements", location: "both", order: 42, open_in_new_tab: false },
  { label: "Request a topic video", url: "/request-a-video", location: "both", order: 44, open_in_new_tab: false },
  { label: "Book online live class", url: "/book-online-live-class", location: "both", order: 45, open_in_new_tab: false },
  { label: "Become a tutor", url: "/tutor/apply", location: "both", order: 47, open_in_new_tab: false },
  { label: "Contact", url: "/contact", location: "both", order: 50, open_in_new_tab: false },
];

function mergeRequiredNavigation(
  managedItems: CmsNavigationItem[] | null | undefined,
): CmsNavigationItem[] {
  if (!managedItems?.length) return requiredPublicNavigation;

  const managedByUrl = new Map(managedItems.map((item) => [item.url, item]));
  const requiredUrls = new Set(requiredPublicNavigation.map((item) => item.url));
  const requiredItems = requiredPublicNavigation.map((requiredItem) => {
    const managedItem = managedByUrl.get(requiredItem.url);
    return managedItem
      ? {
          ...requiredItem,
          ...managedItem,
          label: requiredItem.url === "/request-a-video" ? requiredItem.label : managedItem.label,
          order: requiredItem.order,
          location: "both" as const,
        }
      : requiredItem;
  });
  const customItems = managedItems.filter((item) => !requiredUrls.has(item.url));
  return [...requiredItems, ...customItems];
}

function keepBookingNextToContact(items: CmsNavigationItem[]): CmsNavigationItem[] {
  const bookingIndex = items.findIndex((item) => item.url === "/book-online-live-class");
  const contactIndex = items.findIndex((item) => item.url === "/contact");
  if (bookingIndex < 0 || contactIndex < 0 || bookingIndex === contactIndex - 1) {
    return items;
  }

  const bookingItem = items[bookingIndex];
  const withoutBooking = items.filter((_, index) => index !== bookingIndex);
  const newContactIndex = withoutBooking.findIndex((item) => item.url === "/contact");
  return [
    ...withoutBooking.slice(0, newContactIndex),
    bookingItem,
    ...withoutBooking.slice(newContactIndex),
  ];
}

function navigationFor(location: "header" | "footer", managedItems?: Parameters<typeof mergeRequiredNavigation>[0]) {
  const items = mergeRequiredNavigation(managedItems)
    .filter((item) => item.location === location || item.location === "both")
    .sort((a, b) => a.order - b.order);
  return keepBookingNextToContact(items);
}

export const getManagedNavigation = cache(async (location: "header" | "footer") =>
  navigationFor(location, (await getManagedBootstrap())?.navigation));

/** Built-in links, for markup that must not wait for the managed content. */
export const defaultHeaderNavigation = () => navigationFor("header");

function mapCourse(course: CmsCourse): Course {
  return {
    slug: course.slug,
    title: course.title,
    level: course.academic_level,
    curriculum: course.curriculum,
    price: Number(course.price),
    lessons: course.lesson_count,
    hours: course.estimated_hours,
    description: course.short_description || course.description || "",
    outcomes: course.outcomes ?? [],
    modules: course.modules?.map((module) => module.title) ?? [],
    featured: course.featured,
  };
}

const getCoursePage = (page: number) =>
  cmsFetch<Paginated<CmsCourse>>(`/courses/?page_size=100&page=${page}`);

export async function getManagedCourses(): Promise<Course[]> {
  const first = await getCoursePage(1);
  if (!first?.results?.length) return courses;
  // Counted from the first page, because the CMS may send fewer than were asked for.
  const pageCount = Math.ceil(first.count / first.results.length);
  const rest = await Promise.all(Array.from({ length: pageCount - 1 }, (_, index) => getCoursePage(index + 2)));
  const all = [first, ...rest].flatMap((page) => page?.results ?? []);
  // A course can appear on two pages when one is added between the requests.
  return [...new Map(all.map((course) => [course.slug, mapCourse(course)])).values()];
}

export async function getManagedAnnouncements() {
  if (!cmsBaseUrl) return null;
  try {
    // Announcement visibility changes with scheduling, expiry and manual withdrawal.
    const response = await fetch(`${cmsBaseUrl}/announcements/`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(4_000),
    });
    return response.ok ? prepareAnnouncements(await response.json()) : null;
  } catch {
    return null;
  }
}

// The fetch cache keeps the last successful answer and never stores a 404, so a
// cached course would stay on the website after it is unpublished. Ask the CMS
// each time (it has its own cache), once per page request.
export const getManagedCourse = cache(async (slug: string): Promise<Course | undefined> => {
  const sample = courses.find((item) => item.slug === slug);
  if (!cmsBaseUrl) return sample;
  let failure: unknown;
  try {
    const response = await fetch(`${cmsBaseUrl}/courses/${encodeURIComponent(slug)}/`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(4_000),
    });
    if (response.ok) return mapCourse((await response.json()) as CmsCourse);
    if (response.status === 404) return sample;
    failure = response.status;
  } catch (error) {
    failure = error;
  }
  if (sample) return sample;
  // The course may well exist: show "try again", because "not found" would lose a visitor who wants to buy it.
  throw new Error("The course could not be loaded", { cause: failure });
});