import http from 'k6/http';
import { check, sleep } from 'k6';
import { SharedArray } from 'k6/data';
import execution from 'k6/execution';
import { Rate } from 'k6/metrics';

const site = 'https://16.171.164.5';
const tokens = new SharedArray('disposable staging student sessions', () => JSON.parse(open('/qa/tokens.json')));
const users = Number(__ENV.STUDENT_VUS);
const durations = { 5: '20s', 10: '30s', 20: '45s' };
if (!durations[users] || tokens.length < users) {
  throw new Error('The student load test requires 5, 10 or 20 distinct staging sessions.');
}

const publicRoutes = [
  ['catalogue', '/courses', false],
  ['course_api', '/api/v1/courses/', true],
  ['booking_slots', '/api/v1/live-classes/slots/', true],
  ['video_packages', '/api/v1/video-requests/packages/', true],
];
const studentRoutes = [
  ['student_courses', '/api/v1/student/courses/', true],
  ['student_orders', '/api/v1/student/orders/', true],
  ['student_notifications', '/api/v1/student/notifications/', true],
  ['student_library', '/api/v1/student/library/', true],
];
const serverErrors = new Rate('student_http_5xx');
const protectedReads = new Rate('student_private_success');
const halt = threshold => [{ threshold, abortOnFail: true, delayAbortEval: '12s' }];
const loggedFailures = new Set();

export const options = {
  scenarios: {
    student_reads: { executor: 'constant-vus', vus: users, duration: durations[users], gracefulStop: '5s' },
  },
  thresholds: {
    http_req_failed: halt('rate<=0.01'),
    student_http_5xx: halt('rate<=0.001'),
    http_req_duration: ['p(95)<=1000', 'p(99)<=2000'],
    checks: ['rate>=0.99'],
    student_private_success: halt('rate>=0.99'),
  },
  summaryTrendStats: ['avg', 'p(95)', 'p(99)', 'max'],
};

function read(route, token) {
  const [name, path, expectsJSON] = route;
  const response = http.get(site + path, {
    headers: token ? { Authorization: `Bearer ${token}`, 'User-Agent': 'Amaris-Staging-Student-Load' }
      : { 'User-Agent': 'Amaris-Staging-Student-Load' },
    redirects: 0,
    timeout: '8s',
    tags: { route: name },
  });
  serverErrors.add(response.status >= 500 && response.status < 600);
  if (response.status !== 200) {
    const signature = `${name}:${response.status}:${response.error_code || 0}`;
    if (!loggedFailures.has(signature)) {
      loggedFailures.add(signature);
      const retryAfter = Number(response.headers['Retry-After']);
      console.warn('STUDENT_RESPONSE_ERROR ' + JSON.stringify({
        route: name,
        status: response.status,
        transportCode: response.error_code || null,
        retryAfterSeconds: Number.isFinite(retryAfter) ? retryAfter : null,
      }));
    }
  }
  const valid = check(response, {
    [`${name} returned 200`]: reply => reply.status === 200,
    [`${name} returned the expected content`]: reply => {
      const type = reply.headers['Content-Type'] || '';
      if (!expectsJSON) return type.includes('text/html');
      try {
        const data = reply.json();
        return type.includes('application/json') && data !== null && typeof data === 'object';
      } catch (_) {
        return false;
      }
    },
  });
  if (token) protectedReads.add(valid);
}

export default function () {
  const slot = execution.vu.idInTest - 1;
  const offset = slot + execution.vu.iterationInScenario;
  if (execution.vu.iterationInScenario === 0) sleep((slot % 10) / 10);
  read(publicRoutes[offset % publicRoutes.length]);
  read(studentRoutes[offset % studentRoutes.length], tokens[slot]);
  sleep(2);
}

export function handleSummary(data) {
  const metric = (name, field) => data.metrics[name]?.values[field] ?? null;
  return {
    stdout: 'STUDENT_LOAD ' + JSON.stringify({
      users,
      hold: durations[users],
      observedVUs: metric('vus', 'max'),
      requests: metric('http_reqs', 'count'),
      requestsPerSecond: metric('http_reqs', 'rate'),
      failures: metric('http_req_failed', 'passes'),
      errorRate: metric('http_req_failed', 'rate'),
      http5xxRate: metric('student_http_5xx', 'rate'),
      privateSuccess: metric('student_private_success', 'rate'),
      p95: metric('http_req_duration', 'p(95)'),
      p99: metric('http_req_duration', 'p(99)'),
      checks: metric('checks', 'rate'),
    }) + '\n',
  };
}
