# AWS student workflow QA

Target: `arn:aws:ecs:eu-north-1:110156539003:cluster/amaris-ecs-staging`.

The AWS staging student QA workflow consumes GitHub Actions secrets
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` directly on the runner.
Temporary credentials additionally need `AWS_SESSION_TOKEN`. Secret values are
never read through GitHub APIs or written into source, logs or artifacts.

The first job is read-only discovery. It verifies the AWS account before
inspecting the selected cluster, running services/tasks, container ports,
allowlisted public URL settings, load-balancer listeners and certificate
domains. It does not retrieve Secrets Manager values, change ECS services,
execute commands, create infrastructure, submit payments, or modify student
records. It runs in the existing GitHub `staging` environment and honors its
approval and secret-access rules.

The JSON artifact contains sanitized metadata and candidate endpoints only.
It is discovery evidence, not evidence that end-to-end tests passed. Browser,
authentication, sandbox payment, mobile/tablet/desktop, accessibility and
performance tests follow after identifying the actual student staging endpoint.

## Deployed-site audits

After discovery, the workflow audits the actual public AWS load balancer using
Chromium, Firefox and WebKit at 320, 390, 768, 1024 and 1440 pixels. It checks
public student routes, discovered course pages and anonymous access gates.
Non-read browser requests are blocked. Screenshots and numeric layout reports
are retained as artifacts; authentication tokens and browser storage state are
not recorded.

Lighthouse then measures six public student entry routes on mobile and desktop,
three samples each. The additional remote-site gate requires p75 LCP <= 2.5 s,
CLS <= 0.10 and TBT <= 200 ms. TBT is a lab diagnostic, not INP. Existing build
Lighthouse gates remain unchanged. This does not establish field Core Web Vitals
or signed-in page performance.

Real signup/verification, password login, enrolled lessons/progress, sandbox
settlement and confirmed bookings remain NOT RUN until HTTPS, synthetic student
credentials and sandbox payment configuration have been verified.

## Existing-node SSM transport

When the IPv6-only staging ALB cannot be reached by the runner, discovery selects
SSM only if the previously supplied EC2 node `i-02855f007d15af597` is online.
A separate connection gate forwards runner loopback port 4310 to that ALB on
port 80 using AWS-StartPortForwardingSessionToRemoteHost. No remote shell command,
security group, load balancer, ECS Exec, deployment or paid resource is changed.
The plugin is installed from the official AWS package on disposable runners,
before credentials are supplied. Each browser/performance job closes its own
session and strips AWS credentials and runner tokens from test child processes.

SSM timings include tunnel overhead and do not establish public-site latency,
TLS behavior, IPv4 availability or field Core Web Vitals. Authenticated tests
remain blocked until dedicated synthetic credentials and HTTPS/sandbox settings
are verified. The existing quality/security workflow also runs on this stacked
PR; its release/publish jobs remain disabled for pull_request events.

The initial ALB tunnel did not return an HTTP response. The connection now
resolves a healthy private IPv4 target (port 8080) from the active
`amaris-web-staging-stateless` service's target group, rather than assuming the
SSM node can route to public IPv6. This bypasses the ALB for UI diagnostics and
must not be reported as an ALB, public TLS or public performance pass.

Fresh December dependency discovery identified 45 advisory entries across
DRF 3.17.2 and Pillow 12.3.0. Pins are raised to DRF 3.18.3 and Pillow 13.0.0;
the normal audit and Django tests must pass before treating that blocker as fixed.
Upstream compatibility notes:
- https://www.django-rest-framework.org/community/release-notes/#318x-series
- https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html

Dashboard fixes add usable navigation, genuine active/completed counts, a
distinct retry state on API failure, and first-published-lesson links with
student-scoped API tests. Isolated non-production browser fixtures cover empty,
enrolled, resume and unavailable states without using any student account.
320-pixel coverage is added to the existing browser suite. These fixtures do
not establish that live authentication, progress writes or payments work.

The frontend refresh uses explicit patched framework versions and normal npm
resolution, without --force or --legacy-peer-deps. A patch-only Satori override
raises fflate 0.7.4 to 0.7.5 for GHSA-px8p-9vwx-vf98. The existing private braces
mitigation is preserved. Audit results must be refreshed from the final lock.

## User-confirmed synthetic student

The user confirmed STAGING_STUDENT_EMAIL and STAGING_STUDENT_PASSWORD are
configured for a dedicated synthetic staging student. The student job consumes
those secrets only after the connection gate passes. It can test password
login, private layouts at all five widths, a linked enrolled lesson, a small
saved-position update and reload, sandbox-only checkout inspection and logout.
It never submits the gateway form, captures private screenshots or stores
browser state. Signup/email, payment settlement and booking/notification
delivery are separately NOT RUN. The SSM path is an encrypted staging lab
connection and does not verify public HTTPS, cookie transport or field timing.

At 0ea2324, all 134 responsive/browser checks passed. The prior full Django
suite passed 117 tests. A source-location architecture assertion needed to
follow the extracted security middleware; its security requirements remain.

## Observed AWS and build evidence (2dc3e1)

The SSM connection to the running frontend on private port 3000 passed using
the existing security-group allowance; no network rule was changed.
All three AWS browsers initially reported 100 public-route checks passing and
five dashboard-gate failures. A follow-up probe confirmed both dashboard and
documents reach the login page after the streamed redirect completes. The QA
harness now waits for the redirect before judging the gate. No authentication
exposure was established by those initial failures.

The synthetic-student job received empty values for both named student secrets.
It stopped before login. The user has been asked for the exact names/location;
no credential values were requested or used from chat.

The patched source passed frontend lint/types/build, 46 unit tests,
accessibility checks and median Lighthouse 100/100 on home/courses/contact for
both desktop and mobile (three retained runs each). The deployed AWS mobile lab
had five routes within budget, but its first homepage sample reached LCP 2.76 s
and TBT 293.5 ms; nearest-rank p75 over three samples therefore failed the
unchanged 2.5 s / 200 ms remote budget. This is a real retained lab finding
through SSM, not a field Core Web Vitals result or a pass for the deployed image.

Expanded local coverage added public pages and guards at all five widths.
A focused Firefox reproduction with full-load synchronization showed no
JavaScript errors on the inspected public routes; visual audits now await load
before advancing to another page. Full expanded revalidation is required.
