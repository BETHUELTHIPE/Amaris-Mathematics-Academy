import assert from "node:assert/strict";
import test, { after, beforeEach } from "node:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const complete = {
  mobile: "071 234 5678", country: "ZA", province: "Gauteng", city: "Pretoria", institution: "Synthetic School",
  curriculum: "caps", academic_level: "Grade 12", is_adult: false, parent_name: "Synthetic Parent", parent_email: "parent@example.test", terms_accepted_at: "2026-12-01T00:00:00Z",
};
const mock = `
import { missingRegistrationDetails } from "@/lib/student-registration";
export const state = {};
const account = () => ({ ...(state.google ? {} : complete), ...(state.metadata || {first_name:"Student",last_name:"Learner"}) });
const complete = ${JSON.stringify(complete)};
export function safeRelativePath(path) { return typeof path === "string" && path.startsWith("/") && !path.startsWith("//") ? path : "/dashboard"; }
export const requireVerifiedAccount = requireVerifiedStudent;
export async function getStudentCurriculum() { if (state.scopeError) throw state.scopeError; return state.scope ?? null; }
export async function saveStudentCurriculum(scope) { state.savedScope = scope; if (state.saveError) throw state.saveError; }
export async function requireVerifiedStudent() {
  if (state.guest) throw Object.assign(new Error("NEXT_REDIRECT"), {digest:"NEXT_REDIRECT;replace;/login?next=%2Faccount%2Fcomplete-profile;307;"});
  return { id: "verified-account", email: "verified@example.test", missingDetails: missingRegistrationDetails(account()) };
}
export async function createStudentLiveClassCheckout(slotId, topic, attempt) {
  state.checkout = {slotId, topic, attempt};
  return {
    booking_reference: "LCB-SYNTHETIC",
    gateway_url: "https://sandbox.payfast.co.za/eng/process",
    booking: {
      tutor: "Tutor Example", programme: "CAPS", subject: "Mathematics", level: "Grade 12", topic,
      starts_at: "2026-12-01T13:00:00Z", duration_minutes: 60, amount: "250.00",
    },
  };
}
export function Header() { return null; }
export function Footer() { return null; }
export function PayFastHostedCheckout() { return null; }
export default function Link({children}) { return children; }
export async function createSupabaseServerClient() {
  const client = {
    auth: {
      getUser: async () => ({data: {user: {
        id: state.otherAccount ? "another-account" : "verified-account",
        email_confirmed_at: state.unverified ? null : "2026-10-26T10:00:00Z",
        user_metadata: account(),
      }},error:state.readError || null}),
      updateUser: async input => {
        state.update = input;
        if (state.updateError) return {error:state.updateError};
        state.metadata = {...state.metadata,...input.data};
        return {error:null};
      },
    },
  };
  return client;
}
`;
const stubbed = new Set([
  "@/lib/auth", "@/lib/supabase/server", "@/lib/student-api",
  "@/components/site/header", "@/components/site/footer", "@/components/site/payfast-hosted-checkout",
  "next/link", "server-only", "test:profile",
]);
const root = fileURLToPath(new URL("..", import.meta.url));
const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
  appType:"custom", configFile:false, root,
  plugins:[{
    name:"isolate-profile-account",
    enforce:"pre",
    resolveId(id) {
      if (["registered-booking-name", "student-registration", "student-curriculum", "location-server"].some(name => id === "@/lib/" + name)) return root + id.slice(1) + ".ts";
      if (stubbed.has(id)) return "\0test:profile";
    },
    load(id){if(id==="\0test:profile")return mock;}
  }],
  server:{middlewareMode:true,hmr:false,ws:false}
});
const {state} = await vite.ssrLoadModule("test:profile");
const {completeStudentProfile} = await vite.ssrLoadModule("/app/account/complete-profile/actions.ts");
const {default: LiveClassCheckoutPage} = await vite.ssrLoadModule("/app/book-online-live-class/checkout/page.tsx");
after(()=>vite.close());
beforeEach(()=>{for(const key of Object.keys(state))delete state[key];});
async function destination(form){
  let url;
  await assert.rejects(completeStudentProfile(form),error=>{
    assert.equal(error.message,"NEXT_REDIRECT");
    url=new URL(error.digest.split(";")[2],"https://academy.example.test");
    return true;
  });
  return url;
}
function form(firstName="Amara",lastName="Ndlovu"){
  const data=new FormData();
  data.set("firstName",firstName);
  data.set("lastName",lastName);
  return data;
}
test("a Google student gives every missing detail once, is registered, and returns to the page they wanted",async()=>{
  state.google=true;
  state.metadata={full_name:"Amara Ndlovu"};
  const all={...complete,academicLevel:complete.academic_level,adult:"no",parentName:complete.parent_name,parentEmail:complete.parent_email,terms:"on",schoolCode:"200500013",next:"/courses/algebra"};
  const filled=(changes={})=>{const data=form();for(const [key,value] of Object.entries({...all,...changes}))data.set(key,value);return data;};
  for(const [field,message] of [["mobile",/cell number/],["province",/province/],["city",/city/],["institution",/school/],["curriculum",/curriculum/],["academicLevel",/grade/],["adult",/18 or older/],["parentName",/full name/],["parentEmail",/email address/],["terms",/Terms/]]){
    const refused=await destination(filled({[field]:""}));
    assert.equal(refused.pathname,"/account/complete-profile",field);
    assert.match(refused.searchParams.get("error"),message);
    assert.equal(refused.searchParams.get("next"),"/courses/algebra");
    assert.equal(state.update,undefined);
  }
  for(const mobile of ["-------","12345","071 234 567x"])assert.match((await destination(filled({mobile}))).searchParams.get("error"),/cell number/);
  const done=await destination(filled());
  assert.equal(done.pathname,"/courses/algebra");
  const {terms_accepted_at,...saved}=state.update.data;
  assert.ok(Date.parse(terms_accepted_at)>Date.parse("2026-12-01"));
  const expected={...complete};
  delete expected.terms_accepted_at;
  assert.deepEqual(saved,{first_name:"Amara",last_name:"Ndlovu",school_code:"200500013",...expected});
  assert.deepEqual(state.savedScope,{curriculum:"caps",academic_level:"Grade 12"});
});
test("an existing student is asked only for what is missing and keeps the grade the academy saved",async()=>{
  state.metadata={first_name:"Amara",last_name:"Ndlovu",mobile:"",curriculum:""};
  state.scope={curriculum:"ieb",academic_level:"Grade 9"};
  state.saveError=new Error("API is away");
  const data=form();
  for(const [key,value] of Object.entries({mobile:"+27 71 234 5678",curriculum:"caps",academicLevel:"Grade 12",institution:"Another School",next:"/dashboard"}))data.set(key,value);
  assert.equal((await destination(data)).pathname,"/dashboard");
  assert.deepEqual(state.update,{data:{first_name:"Amara",last_name:"Ndlovu",mobile:"+27 71 234 5678",curriculum:"ieb",academic_level:"Grade 9"}});
});
test("verified student updates OWN registered Supabase metadata and returns to booking",async()=>{
  const data=form();
  data.set("next","/book-online-live-class");
  const result=await destination(data);
  assert.equal(result.pathname,"/book-online-live-class");
  assert.deepEqual(state.update,{data:{first_name:"Amara",last_name:"Ndlovu"}});
});
test("unverified or mismatched student cannot change registration names",async()=>{
  state.unverified=true;
  assert.equal((await destination(form())).pathname,"/account/complete-profile");
  assert.equal(state.update,undefined);
  state.unverified=false;
  state.otherAccount=true;
  assert.equal((await destination(form())).pathname,"/account/complete-profile");
  assert.equal(state.update,undefined);
});
test("incomplete, generic, markup and numeric names cannot be saved",async()=>{
  for(const [a,b] of [["Student","Learner"],["A","Smith"],["<script>","Smith"],["Amara","12345"],["","Smith"]]){
    assert.equal((await destination(form(a,b))).pathname,"/account/complete-profile");
    assert.equal(state.update,undefined);
  }
});
test("provider failures fail closed and do not permit checkout",async()=>{
  state.readError={message:"network"};
  assert.equal((await destination(form())).pathname,"/account/complete-profile");
  assert.equal(state.update,undefined);
  state.readError=null;
  state.updateError={message:"network"};
  assert.equal((await destination(form())).pathname,"/account/complete-profile");
});
test("checkout still reads registration identity on the server, never form-provided payment names",()=>{
  const booking=readFileSync(new URL("../app/book-online-live-class/page.tsx",import.meta.url),"utf8");
  const checkout=readFileSync(new URL("../app/book-online-live-class/checkout/page.tsx",import.meta.url),"utf8");
  const update=readFileSync(new URL("../app/account/complete-profile/actions.ts",import.meta.url),"utf8");
  assert.match(booking,/href="\/account\/complete-profile\?next=\/[a-z/-]+"/);
  assert.match(readFileSync(new URL("../app/dashboard/account/page.tsx",import.meta.url),"utf8"),/href="\/account\/complete-profile\?next=\/[a-z/-]+"/);
  assert.match(checkout,/getVerifiedStudentBookingName\(student\.id\)/);
  assert.match(update,/supabase\.auth\.updateUser/);
  assert.doesNotMatch(update,/form\.get\("userId"\)|form\.get\("email"\)|form\.get\("role"\)/);
});

function checkoutPage(options = {}) {
  return LiveClassCheckoutPage({
    searchParams: Promise.resolve({
      slot: "00000000-0000-4000-8000-000000000301",
      topic: "Algebra",
      attempt: "00000000-0000-4000-8000-000000000302",
      firstName: "Submitted",
      lastName: "Identity",
      ...options,
    }),
  });
}

test("direct checkout requires the account name before asking Django to reserve a slot", async () => {
  await assert.rejects(checkoutPage(), error =>
    error.message === "NEXT_REDIRECT" && error.digest.split(";")[2].startsWith("/account/complete-profile?next=%2Fbook-online-live-class%2Fcheckout"),
  );
  assert.equal(state.checkout, undefined);
});

test("checkout blocks a mismatched or unverified account before creating a hold", async () => {
  state.metadata = {first_name: "Amara", last_name: "Ndlovu"};
  for (const account of ["otherAccount", "unverified", "readError"]) {
    state[account] = true;
    await assert.rejects(checkoutPage(), error =>
      error.message === "NEXT_REDIRECT" && error.digest.split(";")[2].startsWith("/account/complete-profile?next=%2Fbook-online-live-class%2Fcheckout"),
    );
    assert.equal(state.checkout, undefined);
    delete state[account];
  }
});

test("verified checkout uses the registered name and sends only booking choices to Django", async () => {
  state.metadata = {first_name: "Amara", last_name: "Ndlovu"};
  const html = renderToStaticMarkup(await checkoutPage());
  assert.match(html, /Registered student.*Amara Ndlovu/);
  assert.doesNotMatch(html, /Submitted Identity/);
  assert.deepEqual(state.checkout, {
    slotId: "00000000-0000-4000-8000-000000000301",
    topic: "Algebra",
    attempt: "00000000-0000-4000-8000-000000000302",
  });
});

test("PayFast is the only way to pay, even from an old link that names another provider", async () => {
  state.metadata = {first_name: "Amara", last_name: "Ndlovu"};
  const html = renderToStaticMarkup(await checkoutPage({provider: "paystack"}));
  assert.match(html, /Registered student.*Amara Ndlovu/);
  assert.doesNotMatch(html, /Paystack|Choose how to pay/i);
  assert.equal(state.checkout.topic, "Algebra");
});
