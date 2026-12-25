import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

async function source(path) {
  return readFile(new URL(path, import.meta.url), "utf8");
}

test("dashboard preserves protected live course data and offers a working section link", async () => {
  const page = await source("../app/dashboard/page.tsx");
  const navigation = await source("../components/site/dashboard-navigation.tsx");
  const shell = await source("../components/site/student-dashboard-shell.tsx");
  assert.match(page, /requireVerifiedStudent\("\/dashboard"\)/);
  assert.match(page, /await getStudentCourses\(\)/);
  assert.match(page, /getStudentCourses/);
  assert.match(navigation, /label: "Profile & security", href: "\/dashboard\/account"/);
  assert.match(navigation, /label: "My courses", href: "\/dashboard#my-courses"/);
  assert.match(navigation, /label: "Orders & payments", href: "\/dashboard\/orders"/);
  assert.match(navigation, /label: "Notifications", href: "\/dashboard\/notifications"/);
  assert.ok((page.match(/id="my-courses"/g) ?? []).length >= 2, "loaded, empty and retry states retain the course target");
  assert.match(shell, /<DashboardNavigation active=\{active\}/);
  assert.match(navigation, /aria-label="Dashboard navigation"/);
  assert.match(navigation, /aria-current=\{isActive \? "page"/);
  assert.doesNotMatch(navigation, /aria-disabled/);
  assert.match(page, /Course progress is temporarily unavailable/);
});

test("verified students have a direct booking action above dashboard loading", async () => {
  const page = await source("../app/dashboard/page.tsx");
  const booking = await source("../app/book-online-live-class/page.tsx");
  assert.match(page, /requireVerifiedStudent\("\/dashboard"\)[\s\S]*?headerAside=\{[\s\S]*?href="\/book-online-live-class"[\s\S]*?prefetch=\{false\}[\s\S]*?Book an online class[\s\S]*?<Suspense/);
  assert.match(booking, /await requireVerifiedStudent\(`\/book-online-live-class/);
});

test("the workspace header offers a topic video request beside the booking action", async () => {
  const page = await source("../app/dashboard/page.tsx");
  const request = await source("../app/request-a-video/page.tsx");
  const header = page.match(/headerAside=\{[\s\S]*?<StudentCurriculumContext/)?.[0] ?? "";
  assert.match(header, /Book an online class[\s\S]*?href="\/request-a-video"[\s\S]*?prefetch=\{false\}[\s\S]*?min-h-12[\s\S]*?Request a topic video/);
  assert.match(request, /await requireVerifiedStudent\("\/request-a-video"\)/);
});

test("the workspace header uses only the verified student's contact details", async () => {
  const page = await source("../app/dashboard/page.tsx");
  const shell = await source("../components/site/student-dashboard-shell.tsx");
  const contact = await source("../components/site/student-contact-details.tsx");
  assert.match(page, /requireVerifiedStudent\("\/dashboard"\)[\s\S]*?headerDetails=\{[\s\S]*?<StudentContactDetails student=\{user\}/);
  assert.equal((page.match(/<StudentContactDetails /g) ?? []).length, 1);
  assert.match(shell, /id="student-dashboard-title"[\s\S]*?\{headerDetails\}[\s\S]*?\{headerAside\}/);
  assert.match(contact, /\["Full name", student.fullName\]/);
  assert.match(contact, /\["Email address", student.email\]/);
  assert.match(contact, /\["Cell phone number", student.mobile\]/);
  assert.match(contact, /value \|\| "Not on file"/);
});

test("dashboard reflows at small widths, wraps long course names and preserves tap targets", async () => {
  const page = await source("../app/dashboard/page.tsx");
  const navigation = await source("../components/site/dashboard-navigation.tsx");
  const shell = await source("../components/site/student-dashboard-shell.tsx");
  assert.match(navigation, /grid-cols-2[^"]+sm:grid-cols-[34][^"]+lg:grid-cols-1/);
  assert.match(shell, /lg:grid-cols-\[minmax\(0,228px\)_minmax\(0,1fr\)\]/);
  assert.match(page, /grid-cols-2[^"]*xl:grid-cols-4/);
  assert.match(navigation, /min-h-(?:11|12) min-w-0 items-center/);
  assert.match(shell, /\[overflow-wrap:anywhere\]/);
  assert.match(shell, /min-w-0 flex-1/);
  assert.match(page, /min-h-12 w-full items-center justify-center/);
  assert.doesNotMatch(`${page}${navigation}${shell}`, /overflow-x-hidden/, "do not hide horizontal overflow instead of fixing it");
});

test("orders and notifications are protected, responsive and backed by private student APIs", async () => {
  const orders = await source("../app/dashboard/orders/page.tsx");
  const notifications = await source("../app/dashboard/notifications/page.tsx");
  const api = await source("../lib/student-api.ts");
  const invoiceRoute = await source("../app/dashboard/orders/invoice/route.ts");
  assert.match(orders, /requireVerifiedStudent\("\/dashboard\/orders"\)/);
  assert.match(orders, /await getStudentOrders\(\)/);
  assert.match(orders, /sm:grid-cols-3/);
  assert.match(orders, /min-h-12 w-full items-center justify-center/);
  assert.match(notifications, /requireVerifiedStudent\("\/dashboard\/notifications"\)/);
  assert.match(notifications, /await getStudentNotifications\(\)/);
  assert.match(notifications, /\[overflow-wrap:anywhere\]/);
  assert.match(api, /studentFetch<StudentOrder\[]>\("\/student\/orders\/"\)/);
  assert.match(api, /studentFetch<StudentNotification\[]>\("\/student\/notifications\/"\)/);
  assert.match(invoiceRoute, /downloadStudentCourseInvoice\(reference\)/);
  assert.match(invoiceRoute, /"Cache-Control": "private, no-store"/);
  assert.doesNotMatch(`${orders}${notifications}`, /overflow-x-hidden/);
});

test("protected lesson content fits narrow screens without losing the video, body or save action", async () => {
  const page = await source("../app/learn/[courseSlug]/[lessonSlug]/page.tsx");
  assert.match(page, /requireVerifiedStudent\("\/dashboard"\)/);
  assert.match(page, /getProtectedLesson\(courseSlug, lessonSlug\)/);
  assert.match(page, /aspect-video w-full min-w-0/);
  assert.match(page, /loading="lazy"/);
  assert.match(page, /\[overflow-wrap:anywhere\]/);
  assert.match(page, /action=\{saveLessonProgressAction\}/);
  assert.match(page, /min-h-12 w-full items-center justify-center/);
});

test("finishing lessons moves the course on, up to 100%", async () => {
  const page = await source("../app/learn/[courseSlug]/[lessonSlug]/page.tsx");
  assert.match(page, /\(position \+ 1\) \/ lessons\.length/);
  assert.match(page, /name="done" value="1"/);
  const action = await source("../app/learn/actions.ts");
  assert.match(action, /lessonSlug: nextLessonSlug \|\| lessonSlug/);
  assert.match(action, /done \? "progressWhenDone" : "progressPercent"/);
});

test("a student can reach every lesson of a course and download its files", async () => {
  const page = await source("../app/learn/[courseSlug]/[lessonSlug]/page.tsx");
  assert.match(page, /All lessons in this course/);
  assert.match(page, /aria-label="Previous and next lesson"/);
  assert.match(page, /href=\{`\/api\/course-files\/\$\{file\.id\}`\}/);
  assert.match(page, /last_lesson\?\.slug === lessonSlug/);
  const route = await source("../app/api/course-files/[id]/route.ts");
  assert.match(route, /await libraryToken\(\)/);
  assert.match(route, /protocol !== "https:"/);
  assert.match(route, /privateLibraryHeaders/);
});

test("protected checkout wraps references and retains POST redirect to PayFast", async () => {
  const page = await source("../app/checkout/[slug]/page.tsx");
  assert.match(page, /requireVerifiedStudent\("\/dashboard"\)/);
  assert.match(page, /await createStudentCheckout\(slug\)/);
  assert.match(page, /PayFastHostedCheckout/);
  assert.match(page, /break-all font-mono/);
  assert.match(page, /\[overflow-wrap:anywhere\]/);
  const form = await source("../components/site/payfast-hosted-checkout.tsx");
  assert.match(form, /min-h-12 w-full/);
});

test("student profile opens its own verified page, not an expired recovery session", async () => {
  const account = await source("../app/dashboard/account/page.tsx");
  assert.match(account, /requireVerifiedStudent\("\/dashboard\/account"\)/);
  assert.match(account, /<StudentDashboardShell active="profile"/);
  assert.match(account, /href="\/forgot-password"/);
  assert.doesNotMatch(account, /resetPasswordAction|updateUser/);
});
