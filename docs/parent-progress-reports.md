# Progress reports for parents

Every two weeks a parent who agreed is emailed a PDF of what their child did on the website.

- **Who:** a learner under 18 must name a parent or guardian to register; an adult may. Students registered earlier are asked at their next visit.
- **Agreement:** the parent gets a private link and one reminder a week later. No report is written or sent until they agree there. The same link stops the reports. Staff can correct an address, but the parent must then agree again.
- **When:** two weeks run Monday to Sunday, the first from 28 December 2026. Reports go out from 08:00 South African time on the Monday after. If the jobs were off, the latest report goes out when they return.
- **What:** days on the website, live classes, attendance, homework, marks, course progress, lessons and files opened, AI Tutor activities, video requests, payments and coming classes. Complaints, support messages and assistant chats are never included.
- **Switch:** `AMARIS_PARENT_REPORTS_ENABLED=true` on the jobs worker. While it is off no parent is emailed, but details are still collected. `PUBLIC_SITE_URL` must be set there for the links.
- **Admin:** Students > Parents ("See report" shows the last 14 days without sending) and Students > Parent progress reports.

`content_studentactivity` keeps one row for each thing a student opened on a day, for 90 days. Course progress shows a change only when the previous report recorded a starting point.

This is separate from the AI Tutor guardian sharing in `math-tutor-guardian-sharing.md`, which stays switched off.
