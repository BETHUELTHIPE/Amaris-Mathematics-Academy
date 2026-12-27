import assert from "node:assert/strict";
import test, { after, beforeEach } from "node:test";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
// Isolated fixture only; never use this signing secret in a real environment.
process.env.PASSWORD_RECOVERY_SIGNING_SECRET = "test-only-recovery-signing-secret-" + "v".repeat(48);
const mockModule = `
export const state = {};
export function getSiteUrl() { return "https://academy.example.test"; }
export async function isGoogleSignInAvailable() { return state.googleOn === true; }
export function safeRelativePath(path) { if (typeof path !== "string" || !path.startsWith("/") || path.startsWith("//")) return "/dashboard"; return path; }
export async function getPasswordRecoveryCookieStore() {
  return {
    get: name => { state.cookieLookedUp = name; return state.recoveryCookie ? { value: state.recoveryCookie } : undefined; },
    set: (name, value, options) => { state.cookieSet = { name, value, options }; },
  };
}
export async function createSupabaseServerClient() {
  if (state.unavailable) throw new Error("private configuration details");
  return { auth: {
    signUp: async (input) => { state.signup = input; if (state.networkFailure) throw new Error("private network details"); return state.response; },
    resend: async (input) => { state.resend = input; return { error: state.resendError }; },
    signInWithOtp: async (input) => { state.loginOtp = input; return { error: state.loginOtpError }; },
    signInWithPassword: async (input) => { state.passwordLogin = input; return { error: state.passwordError ?? null }; },
    signInWithOAuth: async (input) => { state.oauth = input; return state.oauthError ? { data: { url: null }, error: state.oauthError } : { data: { url: "https://accounts.example.test/start" }, error: null }; },
    resetPasswordForEmail: async (email, options) => { state.recoveryRequest = { email, options }; if (state.recoveryNetworkError) throw Error("Private network details"); return { error: state.recoveryError ?? null }; },
    updateUser: async (input) => { state.updatedPassword = input; return { error: state.passwordUpdateError ?? null }; },
    getUser: async () => ({ data: { user: { id: "synthetic-user", email_confirmed_at: state.unverified ? null : "2026-10-25" } }, error: state.userError }),
    getClaims: async () => ({ data: { claims: { sub: "synthetic-user", session_id: state.sessionId || "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" } }, error: state.claimsError }),
    verifyOtp: async (input) => { state.otp = input; return { data: state.otpData, error: state.otpError }; },
    signOut: async (input) => { state.signOut = input; return { error: null }; }
  } };
}
export const studentProfiles = { userId: "user_id" };
export function getDb() {
  state.mirrorCalls = (state.mirrorCalls || 0) + 1;
  if (state.mirrorUnavailable) throw new Error("no optional mirror");
  return { insert: () => ({ values: (values) => ({ onConflictDoUpdate: async () => { state.mirror = values; } }) }) };
}
`;
const stubbed = new Set([
  "@/lib/supabase/config", "@/lib/supabase/server",
  "@/lib/auth", "@/db", "@/db/schema", "@/lib/password-recovery-cookies",
]);
const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
  appType: "custom", configFile: false, root,
  plugins: [{
    name: "isolated-auth-dependencies", enforce: "pre",
    resolveId(id) { if (id === "@/lib/google-sign-in" || id === "@/lib/student-curriculum" || id === "@/lib/student-registration" || id === "@/lib/location-server" || id === "@/lib/location-data" || id === "@/lib/verified-account-email" || id === "@/lib/password-recovery" || id === "@/lib/password-recovery-proof") return fileURLToPath(new URL("../lib/" + id.split("/").at(-1) + ".ts", import.meta.url)); if (stubbed.has(id) || id === "test:auth-state") return "\0test:auth-state"; },
    load(id) { if (id === "\0test:auth-state") return mockModule; },
  }],
  server: { middlewareMode: true, hmr: false, ws: false },
});
const { state } = await vite.ssrLoadModule("test:auth-state");
const { registerAction, resendVerificationAction, verifyEmailAction, loginAction, sendLoginCodeAction, verifyLoginCodeAction, forgotPasswordAction, verifyRecoveryCodeAction, resetPasswordAction, googleAuthAction } = await vite.ssrLoadModule("/app/auth/actions.ts");
after(() => vite.close());
beforeEach(() => {
  for (const key of Object.keys(state)) delete state[key];
  state.response = { data: { user: { id: "synthetic-user", identities: [{ id: "synthetic-identity" }] }, session: null }, error: null };
  state.otpData = { session: { access_token: "verified-login-session" }, user: { id: "synthetic-user", email_confirmed_at: "2026-10-25T10:00:00Z" } };
});

function registration(overrides = {}) {
  const form = new FormData();
  for (const [key, value] of Object.entries({
    firstName: " Synthetic ", lastName: " Student ", email: " Student@Example.test ",
    mobile: "0710000000", country: "ZA", city: "Pretoria", province: "Gauteng", institution: "Synthetic School",
    curriculum: "caps", academicLevel: "Grade 12", adult: "no", parentName: " Synthetic Parent ", parentEmail: " Parent@Example.test ", password: "Synthetic-Only-729!", confirmPassword: "Synthetic-Only-729!", terms: "on", ...overrides,
  })) form.set(key, value);
  return form;
}
async function redirectUrl(action, form) {
  await assert.rejects(action(form), (error) => {
    assert.equal(error.message, "NEXT_REDIRECT");
    assert.ok(error.digest);
    state.destination = new URL(error.digest.split(";")[2], "https://academy.example.test");
    return true;
  });
  return state.destination;
}

test("forgot password sends branded Supabase recovery to restricted route without account disclosure", async () => {
  const form = registration();
  const url = await redirectUrl(forgotPasswordAction, form);
  assert.equal(url.pathname, "/forgot-password");
  assert.equal(url.searchParams.get("sent"), "1");
  assert.equal(state.recoveryRequest.email, "student@example.test");
  assert.equal(state.recoveryRequest.options.redirectTo, "https://academy.example.test/reset-password/verify");
});

test("forgot password rejects invalid email and never claims a failed reset email was sent", async () => {
  const form = registration({ email: "invalid" });
  assert.equal((await redirectUrl(forgotPasswordAction, form)).pathname, "/forgot-password");
  assert.equal(state.recoveryRequest, undefined);
  form.set("email", "student@example.test");
  state.recoveryError = { code: "unexpected_failure", status: 500, message: "SMTP failed" };
  const failed = await redirectUrl(forgotPasswordAction, form);
  assert.equal(failed.pathname, "/forgot-password");
  assert.equal(failed.searchParams.has("sent"), false);
  assert.match(failed.searchParams.get("error"), /could not be requested/);
  state.recoveryError = null;
  state.recoveryNetworkError = true;
  const unavailable = await redirectUrl(forgotPasswordAction, form);
  assert.equal(unavailable.searchParams.has("sent"), false);
  assert.match(unavailable.searchParams.get("error"), /temporarily unavailable/);
});

test("reset link uses a POST-only verification step and grants short-lived proof", async () => {
  const form = registration();
  form.set("token_hash", "pkce_abcdefghijklmnopqrstuvwxyz1234567890");
  const redirectTo = await redirectUrl(verifyRecoveryCodeAction, form);
  assert.equal(redirectTo.pathname, "/reset-password");
  assert.deepEqual(state.otp, { token_hash: "pkce_abcdefghijklmnopqrstuvwxyz1234567890", type: "recovery" });
  assert.equal(state.cookieSet.name, "amaris-password-recovery");
  assert.match(state.cookieSet.value, /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/);
  assert.notEqual(state.cookieSet.value, "1");
  assert.equal(state.cookieSet.options.path, "/reset-password");
  assert.equal(state.cookieSet.options.httpOnly, true);
  assert.equal(state.cookieSet.options.maxAge, 900);
});

test("manual six-digit recovery verification works when email scanners prefetch links", async () => {
  const form = registration({ token: "123456" });
  const result = await redirectUrl(verifyRecoveryCodeAction, form);
  assert.equal(result.pathname, "/reset-password");
  assert.deepEqual(state.otp, { email: "student@example.test", token: "123456", type: "recovery" });
});

test("recovery rejects invalid, expired and unverified identities", async () => {
  const form = registration({ token: "1234" });
  assert.equal((await redirectUrl(verifyRecoveryCodeAction, form)).pathname, "/reset-password/verify");
  assert.equal(state.otp, undefined);
  form.set("token", "123456");
  state.otpError = { code: "otp_expired" };
  assert.equal((await redirectUrl(verifyRecoveryCodeAction, form)).pathname, "/reset-password/verify");
  state.otpError = null;
  state.unverified = true;
  assert.equal((await redirectUrl(verifyRecoveryCodeAction, form)).pathname, "/reset-password/verify");
  assert.equal(state.cookieSet, undefined);
  assert.deepEqual(state.signOut, { scope: "local" });
});

test("unverified or expired recovery links cannot update a student's password", async () => {
  const form = registration({ password: "Replacement-Password-218!", confirmPassword: "Replacement-Password-218!" });
  const noProof = await redirectUrl(resetPasswordAction, form);
  assert.equal(noProof.pathname, "/forgot-password");
  assert.equal(state.updatedPassword, undefined);
  state.recoveryCookie = "1";
  assert.equal((await redirectUrl(resetPasswordAction, form)).pathname, "/forgot-password");
  const code = registration({ token: "123456" });
  assert.equal((await redirectUrl(verifyRecoveryCodeAction, code)).pathname, "/reset-password");
  state.recoveryCookie = state.cookieSet.value;
  state.unverified = true;
  const noVerifiedUser = await redirectUrl(resetPasswordAction, form);
  assert.equal(noVerifiedUser.pathname, "/forgot-password");
  assert.equal(state.updatedPassword, undefined);
});

test("valid password reset enforces strength and matching confirmation, then revokes sessions", async () => {
  const form = registration({ password: "weak", confirmPassword: "weak" });
  assert.equal((await redirectUrl(verifyRecoveryCodeAction, registration({ token: "123456" }))).pathname, "/reset-password");
  state.recoveryCookie = state.cookieSet.value;
  assert.equal((await redirectUrl(resetPasswordAction, form)).pathname, "/reset-password");
  assert.equal(state.updatedPassword, undefined);
  form.set("password", "Secure-New-Password-218!");
  assert.equal((await redirectUrl(resetPasswordAction, form)).pathname, "/reset-password");
  assert.equal(state.updatedPassword, undefined);
  form.set("confirmPassword", "Secure-New-Password-218!");
  state.passwordUpdateError = { message: "Unable to update password" };
  assert.equal((await redirectUrl(resetPasswordAction, form)).pathname, "/reset-password");
  state.passwordUpdateError = null;
  const success = await redirectUrl(resetPasswordAction, form);
  assert.equal(success.pathname, "/login");
  assert.equal(success.searchParams.get("password_updated"), "1");
  assert.deepEqual(state.updatedPassword, { password: "Secure-New-Password-218!" });
  assert.deepEqual(state.signOut, { scope: "global" });
  assert.equal(state.cookieSet.name, "amaris-password-recovery");
  assert.equal(state.cookieSet.options.path, "/reset-password");
  assert.equal(state.cookieSet.options.maxAge, 0);
});

test("students, tutors, applicants and future registered roles use one recovery and verified email gate", async () => {
  // Roles are not passed to Supabase recovery: the same verified account
  // ownership proof protects every role without permitting role escalation.
  for (const [role, email] of [
    ["student", "student@example.test"],
    ["tutor", "tutor@example.test"],
    ["applicant", "applicant@example.test"],
    ["future-sponsor", "sponsor@example.test"],
  ]) {
    const form = registration({ email, token: "123456", password: "Replaced-Password-281!", confirmPassword: "Replaced-Password-281!" });
    const requested = await redirectUrl(forgotPasswordAction, form);
    assert.equal(requested.pathname, "/forgot-password", role);
    assert.equal(requested.searchParams.get("sent"), "1", role);
    assert.equal(state.recoveryRequest.email, email, role);
    assert.equal(state.recoveryRequest.options.redirectTo, "https://academy.example.test/reset-password/verify", role);

    state.otpData = { session: { access_token: "synthetic-recovery" }, user: { id: "synthetic-user", email_confirmed_at: "2026-10-26" } };
    assert.equal((await redirectUrl(verifyRecoveryCodeAction, form)).pathname, "/reset-password", role);
    assert.deepEqual(state.otp, { email, token: "123456", type: "recovery" }, role);
    assert.equal(state.cookieSet.options.httpOnly, true, role);
    state.recoveryCookie = state.cookieSet.value;
    state.unverified = false;
    assert.equal((await redirectUrl(resetPasswordAction, form)).pathname, "/login", role);
    assert.deepEqual(state.updatedPassword, { password: "Replaced-Password-281!" }, role);
    assert.deepEqual(state.signOut, { scope: "global" }, role);
    assert.equal(state.cookieSet.options.maxAge, 0, role);
  }
});

test("valid registration passes all profile fields and waits for email verification", async () => {
  const url = await redirectUrl(registerAction, registration({ schoolCode: "200500013" }));
  assert.equal(url.pathname, "/verify-email");
  assert.equal(url.searchParams.get("email"), "student@example.test");
  assert.deepEqual(state.signup.options.data, {
    first_name: "Synthetic", last_name: "Student", mobile: "0710000000", country: "ZA", city: "Pretoria", province: "Gauteng",
    institution: "Synthetic School", school_code: "200500013", curriculum: "caps", academic_level: "Grade 12",
    is_adult: false, parent_name: "Synthetic Parent", parent_email: "parent@example.test", terms_accepted_at: state.signup.options.data.terms_accepted_at,
  });
  assert.ok(Number.isFinite(Date.parse(state.signup.options.data.terms_accepted_at)));
  assert.equal(state.signup.options.emailRedirectTo, "https://academy.example.test/auth/confirm?next=/dashboard");
  assert.equal(state.mirrorCalls, undefined);
});

test("new students choose Grade 8 to 12, and a made-up school code is dropped", async () => {
  const refused = await redirectUrl(registerAction, registration({ academicLevel: "Grade 7" }));
  assert.equal(refused.pathname, "/register");
  assert.match(refused.searchParams.get("error"), /grade or a level|grade or level/);
  assert.equal(state.signup, undefined);
  for (const academicLevel of ["Grade 8", "Grade 9", "Grade 10", "Grade 11", "Grade 12"]) {
    assert.equal((await redirectUrl(registerAction, registration({ academicLevel, schoolCode: "<x> y" }))).pathname, "/verify-email");
    assert.equal(state.signup.options.data.school_code, "");
  }
});

test("a student under 18 names a parent who is not themselves, and an adult may", async () => {
  for (const [changes, message] of [
    [{ adult: "" }, /18 or older/], [{ parentName: "" }, /full name/], [{ parentEmail: "nowhere" }, /email address/],
    [{ parentEmail: "STUDENT@example.test" }, /not yours/], [{ adult: "yes", parentEmail: "" }, /email address/],
  ]) {
    const url = await redirectUrl(registerAction, registration(changes));
    assert.equal(url.pathname, "/register");
    assert.match(url.searchParams.get("error"), message);
    assert.equal(state.signup, undefined);
  }
  assert.equal((await redirectUrl(registerAction, registration({ adult: "yes", parentName: "", parentEmail: "" }))).pathname, "/verify-email");
  assert.equal(state.signup.options.data.is_adult, true);
  assert.equal(state.signup.options.data.parent_email, "");
});

test("a school teacher registers with a school, grades and subjects, and without a parent", async () => {
  const teacher = ({ grades = ["caps:Grade 8"], subjects = ["Mathematics"], ...changes } = {}) => {
    const form = registration({ accountType: "teacher", adult: "", parentName: "", parentEmail: "", ...changes });
    form.delete("curriculum");
    form.delete("academicLevel");
    grades.forEach(grade => form.append("teachingGrade", grade));
    subjects.forEach(subject => form.append("teachingSubject", subject));
    return form;
  };
  const form = teacher({ grades: ["university:University", "ncv:NCV Level 4", "ieb:Grade 12"], otherSubjects: " Life  Sciences, mathematics," });
  assert.equal((await redirectUrl(registerAction, form)).pathname, "/verify-email");
  const { account_type, is_adult, parent_email, curriculum, academic_level, teaching_grades, teaching_subjects } = state.signup.options.data;
  assert.deepEqual([account_type, is_adult, parent_email], ["teacher", true, ""]);
  assert.deepEqual([curriculum, academic_level], ["ieb", "Grade 12"], "they start in the first class they ticked");
  assert.deepEqual(teaching_grades, ["ieb:Grade 12", "ncv:NCV Level 4", "university:University"]);
  assert.deepEqual(teaching_subjects, ["Mathematics", "Life Sciences"]);
  for (const [changes, message] of [
    [{ grades: [] }, /grade or level that you teach/], [{ grades: ["adult:Adult learner"] }, /grade or level that you teach/],
    [{ subjects: [] }, /subject that you teach/], [{ otherSubjects: "x" }, /each subject/],
    [{ otherSubjects: "Aa,Bb,Cc,Dd,Ee,Ff,Gg,Hh" }, /at most 8/],
    [{ institution: "" }, /school/], [{ mobile: "" }, /cell number/], [{ country: "" }, /./],
  ]) {
    state.signup = undefined;
    const url = await redirectUrl(registerAction, teacher(changes));
    assert.equal(url.pathname, "/teachers/register");
    assert.match(url.searchParams.get("error"), message);
    assert.equal(state.signup, undefined);
  }
});

test("registration keeps CAPS, IEB and NC(V) selections distinct", async () => {
  for (const [curriculum, academicLevel] of [["caps", "Grade 10"], ["ieb", "Grade 10"], ["ncv", "NCV Level 3"]]) {
    const url = await redirectUrl(registerAction, registration({ curriculum, academicLevel }));
    assert.equal(url.pathname, "/verify-email");
    assert.equal(state.signup.options.data.curriculum, curriculum);
    assert.equal(state.signup.options.data.academic_level, academicLevel);
  }
});

test("registration rejects a level from another curriculum before signup", async () => {
  for (const [curriculum, academicLevel] of [["caps", "Grade 13"], ["ieb", "NCV Level 2"], ["ncv", "Grade 10"], ["prototype", "Grade 10"]]) {
    const url = await redirectUrl(registerAction, registration({ curriculum, academicLevel }));
    assert.equal(url.pathname, "/register");
    assert.match(url.searchParams.get("error"), /curriculum/i);
    assert.equal(state.signup, undefined);
  }
});

test("invalid details never reach the auth provider", async () => {
  for (const override of [{ terms: "" }, { confirmPassword: "different" }, { email: "invalid" }, { mobile: "bad" }]) {
    const url = await redirectUrl(registerAction, registration(override));
    assert.equal(url.pathname, "/register");
    assert.ok(url.searchParams.get("error"));
    assert.equal(state.signup, undefined);
  }
});

test("every field on the registration form is required, with a message that names it", async () => {
  for (const [field, message] of [
    ["firstName", /first name/], ["lastName", /last name/], ["email", /email address/], ["mobile", /cell number/],
    ["country", /country/], ["province", /province/], ["city", /city/], ["curriculum", /curriculum/], ["academicLevel", /grade/],
    ["institution", /school/], ["password", /password/], ["confirmPassword", /password/], ["terms", /Terms/],
  ]) {
    for (const drop of [false, true]) {
      const form = registration({ [field]: "" });
      if (drop) form.delete(field);
      const url = await redirectUrl(registerAction, form);
      assert.equal(url.pathname, "/register", field);
      assert.match(url.searchParams.get("error"), message, field);
      assert.equal(state.signup, undefined);
    }
  }
  for (const mobile of ["-------", "123456", "0".repeat(16)]) {
    assert.match((await redirectUrl(registerAction, registration({ mobile }))).searchParams.get("error"), /cell number/);
  }
  for (const mobile of ["(071) 234-5678", "+248 4 123 456", "0712345678"]) {
    assert.equal((await redirectUrl(registerAction, registration({ mobile }))).pathname, "/verify-email");
  }
});

test("duplicate errors and obfuscated responses keep the same neutral verification route", async () => {
  const normal = (await redirectUrl(registerAction, registration())).href;
  for (const code of ["user_already_exists", "email_exists"]) {
    state.response = { data: { user: null, session: null }, error: { code } };
    assert.equal((await redirectUrl(registerAction, registration())).href, normal);
  }
  state.response = { data: { user: { id: "obfuscated", identities: [] }, session: null }, error: null };
  assert.equal((await redirectUrl(registerAction, registration())).href, normal);
  assert.equal(state.mirrorCalls, undefined);
});

test("only a verified authenticated signup can reach the dashboard", async () => {
  state.response.data.session = { access_token: "synthetic-token" };
  assert.equal((await redirectUrl(registerAction, registration())).pathname, "/verify-email");
  state.response.data.user.email_confirmed_at = "2026-09-22T10:00:00Z";
  assert.equal((await redirectUrl(registerAction, registration())).pathname, "/dashboard");
  assert.equal(state.mirror.userId, "synthetic-user");
});

test("optional mirror failure does not fail verified signup", async () => {
  state.response.data.session = { access_token: "synthetic-token" };
  state.response.data.user.email_confirmed_at = "2026-09-22T10:00:00Z";
  state.mirrorUnavailable = true;
  assert.equal((await redirectUrl(registerAction, registration())).pathname, "/dashboard");
});

for (const [code, expected] of [
  ["over_email_send_rate_limit", /Wait a few minutes/],
  ["weak_password", /stronger password/],
  ["email_address_invalid", /Check your email/],
  ["email_address_not_authorized", /delivery is unavailable/],
  ["signup_disabled", /registrations are temporarily unavailable/],
  ["unexpected_failure", /contact us/i],
]) {
  test(`signup handles ${code} without disclosing raw errors`, async (t) => {
    const log = t.mock.method(console, "error", () => {});
    state.response.error = { code, status: 400, message: "private email and database details" };
    const url = await redirectUrl(registerAction, registration());
    assert.equal(url.pathname, "/register");
    assert.match(url.searchParams.get("error"), expected);
    assert.doesNotMatch(JSON.stringify(log.mock.calls.map(call => call.arguments)), /private|student@example|Synthetic-Only/);
    assert.equal(state.mirrorCalls, undefined);
  });
}

test("network and configuration failures offer retry and account recovery", async (t) => {
  t.mock.method(console, "error", () => {});
  for (const key of ["unavailable", "networkFailure"]) {
    state[key] = true;
    const url = await redirectUrl(registerAction, registration());
    assert.match(url.searchParams.get("error"), /temporarily unavailable/);
    delete state[key];
  }
});

test("missing user cannot be reported as successful registration", async (t) => {
  t.mock.method(console, "error", () => {});
  state.response.data.user = null;
  assert.equal((await redirectUrl(registerAction, registration())).pathname, "/register");
});

test("failed resend never reports an email was sent", async (t) => {
  t.mock.method(console, "error", () => {});
  state.resendError = { code: "unexpected_failure", status: 500 };
  const url = await redirectUrl(resendVerificationAction, registration());
  assert.ok(url.searchParams.get("error"));
  assert.equal(url.searchParams.has("resent"), false);
  state.resendError = null;
  assert.equal((await redirectUrl(resendVerificationAction, registration())).searchParams.get("resent"), "1");
});

test("resend connection failure keeps recovery on the verification page", async (t) => {
  t.mock.method(console, "error", () => {});
  state.unavailable = true;
  const url = await redirectUrl(resendVerificationAction, registration());
  assert.equal(url.pathname, "/verify-email");
  assert.match(url.searchParams.get("error"), /could not be requested/);
  assert.equal(url.searchParams.has("resent"), false);
});

test("six-digit verification rejects invalid or expired codes and accepts valid codes", async () => {
  const form = registration();
  form.set("token", "123");
  assert.equal((await redirectUrl(verifyEmailAction, form)).pathname, "/verify-email");
  assert.equal(state.otp, undefined);
  form.set("token", "123456");
  state.otpError = { code: "otp_expired" };
  assert.equal((await redirectUrl(verifyEmailAction, form)).pathname, "/verify-email");
  state.otpError = null;
  assert.equal((await redirectUrl(verifyEmailAction, form)).pathname, "/dashboard");
  assert.deepEqual(state.otp, { email: "student@example.test", token: "123456", type: "signup" });
});

test("every student password login checks authoritative verified email and clears unverified sessions", async () => {
  const form = registration();
  form.set("next", "/dashboard/courses");
  assert.equal((await redirectUrl(loginAction, form)).pathname, "/dashboard/courses");
  assert.equal(state.passwordLogin.email, "student@example.test");

  state.unverified = true;
  const blocked = await redirectUrl(loginAction, form);
  assert.equal(blocked.pathname, "/verify-email");
  assert.deepEqual(state.signOut, { scope: "local" });

  state.unverified = false;
  state.userError = { message: "Auth server unavailable" };
  assert.equal((await redirectUrl(loginAction, form)).pathname, "/verify-email");
  assert.deepEqual(state.signOut, { scope: "local" });
});

test("email sign-in sends a code only for an existing student account", async () => {
  const form = registration();
  form.set("next", "/dashboard/courses");
  const url = await redirectUrl(sendLoginCodeAction, form);
  assert.equal(url.pathname, "/login/code");
  assert.equal(url.searchParams.get("email"), "student@example.test");
  assert.equal(url.searchParams.get("next"), "/dashboard/courses");
  assert.equal(state.loginOtp.email, "student@example.test");
  assert.equal(state.loginOtp.options.shouldCreateUser, false);
  assert.equal(state.loginOtp.options.emailRedirectTo, "https://academy.example.test/auth/confirm?next=%2Fdashboard%2Fcourses");
  assert.equal(state.signup, undefined);
});

test("login code request never reveals missing student accounts", async () => {
  state.loginOtpError = { code: "user_not_found", message: "User not found", status: 422 };
  const url = await redirectUrl(sendLoginCodeAction, registration());
  assert.equal(url.pathname, "/login/code");
  assert.equal(url.searchParams.get("sent"), "1");
  assert.equal(state.loginOtp.options.shouldCreateUser, false);
});

test("six-digit login OTP is validated and exchanged for a verified session", async () => {
  const form = registration();
  form.set("token", " 12 34 56 ");
  form.set("next", "/dashboard/courses");
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/dashboard/courses");
  assert.deepEqual(state.otp, { email: "student@example.test", token: "123456", type: "email" });

  form.set("token", "12345");
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/login/code");
  assert.equal(state.otp.token, "123456");
});

test("expired codes, missing sessions and unverified identities never sign in", async () => {
  const form = registration();
  form.set("token", "123456");
  state.otpError = { code: "otp_expired" };
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/login/code");
  state.otpError = null;
  state.otpData = { session: null, user: { email_confirmed_at: "2026-10-25T10:00:00Z" } };
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/login/code");
  state.otpData = { session: { access_token: "synthetic" }, user: { email_confirmed_at: null } };
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/login/code");
  assert.deepEqual(state.signOut, { scope: "local" });
});

test("email confirmation does not grant dashboard access without a verified session", async () => {
  const form = registration();
  form.set("token", "123456");
  state.otpData = { session: null, user: { email_confirmed_at: null } };
  assert.equal((await redirectUrl(verifyEmailAction, form)).pathname, "/verify-email");
});

test("login code redirects reject unsafe return paths", async () => {
  const form = registration();
  form.set("token", "123456");
  form.set("next", "https://attacker.example.test/steal");
  assert.equal((await redirectUrl(verifyLoginCodeAction, form)).pathname, "/dashboard");
});

test("both branded Supabase email templates show the generated six-digit OTP", () => {
  const confirmation = readFileSync(new URL("../email-templates/confirm-signup.html", import.meta.url), "utf8");
  const loginEmail = readFileSync(new URL("../email-templates/magic-link-login.html", import.meta.url), "utf8");
  for (const html of [confirmation, loginEmail]) {
    assert.ok(html.includes("{{ .Token }}"));
    assert.match(html, /six[- ]digit/);
    assert.doesNotMatch(html, /123456|654321/);
  }
  assert.ok(confirmation.includes("{{ .ConfirmationURL }}"));
  assert.ok(loginEmail.includes("{{ .ConfirmationURL }}"));
  assert.doesNotMatch(loginEmail, /localhost:3000/);
});

test("Google sign-in starts only when the provider is on, and failures return to the right page", async (t) => {
  t.mock.method(console, "error", () => {});
  const from = (next) => { const form = new FormData(); form.set("next", next); return form; };

  const off = await redirectUrl(googleAuthAction, from("/tutor/dashboard"));
  assert.equal(off.pathname, "/tutor/login");
  assert.match(off.searchParams.get("error"), /use your email/);
  assert.equal(state.oauth, undefined);

  state.googleOn = true;
  const started = await redirectUrl(googleAuthAction, from("/tutor/apply"));
  assert.equal(started.href, "https://accounts.example.test/start");
  assert.equal(state.oauth.provider, "google");
  assert.equal(state.oauth.options.redirectTo, "https://academy.example.test/auth/callback?next=%2Ftutor%2Fapply");

  state.oauthError = { code: "unexpected_failure", status: 500 };
  const failed = await redirectUrl(googleAuthAction, from("/dashboard/orders"));
  assert.equal(failed.pathname, "/login");
  assert.equal(failed.searchParams.get("next"), "/dashboard/orders");
});
