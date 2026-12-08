import { mkdirSync, readFileSync, writeFileSync, appendFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const base = process.env.AWS_STUDENT_BASE_URL?.replace(/\/$/, "");
if (!base || !process.env.AWS_DISCOVERY_CONFIRMED) throw new Error("Expected the discovered AWS staging load balancer.");
const profile = process.env.QA_PERF_PROFILE || "mobile";
if (!["mobile", "desktop"].includes(profile)) throw new Error("Unknown Lighthouse profile.");
const frontend = fileURLToPath(new URL("../../frontend/", import.meta.url));
const root = path.resolve("artifacts/aws-performance", profile);
mkdirSync(root, {recursive: true});
const routes = ["/", "/courses", "/login", "/register", "/book-online-live-class", "/contact"];
const rows = [];
for (const route of routes) {
  const samples = [];
  for (let run = 1; run <= 3; run++) {
    const file = path.join(root, (route.slice(1).replaceAll("/", "-") || "home") + "-" + run + ".json");
    const args = [base + route, "--quiet", "--output=json", "--output-path=" + file,
      "--chrome-flags=--headless --no-sandbox --disable-dev-shm-usage"];
    if (profile === "desktop") args.push("--preset=desktop", "--throttling-method=provided");
    const processResult = spawnSync(path.join(frontend, "node_modules/.bin/lighthouse"), args, {cwd: frontend, encoding:"utf8", timeout:120000});
    if (processResult.status !== 0) { samples.push({status:"FAIL", error:"Lighthouse process failed"}); continue; }
    const report = JSON.parse(readFileSync(file, "utf8"));
    if (report.runtimeError) { samples.push({status:"FAIL", error:report.runtimeError.code}); continue; }
    const value = (name) => report.audits[name]?.numericValue;
    samples.push({
      status:"PASS",
      lcp_ms:value("largest-contentful-paint"),
      cls:value("cumulative-layout-shift"),
      tbt_ms:value("total-blocking-time"),
      performance_score:report.categories.performance.score,
      http_status:report.audits["http-status-code"]?.score,
    });
  }
  const p75 = (key) => {
    const values = samples.filter(x=>x.status==="PASS").map(x=>x[key]).filter(Number.isFinite).sort((a,b)=>a-b);
    return values.length === 3 ? values[Math.ceil(values.length*0.75)-1] : null;
  };
  const metrics = {lcp_ms:p75("lcp_ms"), cls:p75("cls"), tbt_ms:p75("tbt_ms")};
  const passed = samples.length===3 && samples.every(x=>x.status==="PASS" && x.http_status===1) &&
    metrics.lcp_ms !== null && metrics.lcp_ms <= 2500 &&
    metrics.cls !== null && metrics.cls <= 0.1 &&
    metrics.tbt_ms !== null && metrics.tbt_ms <= 200;
  const row = {route, profile, status:passed?"PASS":"FAIL", p75:metrics, samples};
  rows.push(row);
  console.log("AMARIS_PERFORMANCE_ROUTE="+JSON.stringify(row));
}
const result = {base_url:base, profile, routes:rows,
  transport:process.env.QA_TRANSPORT || "direct", source_url:process.env.AWS_STUDENT_SOURCE_URL || base,
  transport_limit:"SSM lab timings include tunnel overhead and bypass the ALB; public performance is not established.",
  scope:"Read-only Lighthouse lab checks of deployed AWS anonymous routes. Field INP and authenticated pages are not measured.",
  thresholds:{lcp_ms:2500, cls:0.1, tbt_ms:200},
  existing_gates:"Existing production-build Lighthouse score and timing gates are unchanged."};
writeFileSync(path.join(root,"summary.json"),JSON.stringify(result,null,2)+"\n");
if (process.env.GITHUB_STEP_SUMMARY) {
  appendFileSync(process.env.GITHUB_STEP_SUMMARY, "## AWS Lighthouse: "+profile+"\n\n"+
    rows.map(x=>x.status+" "+x.route+" — p75 LCP "+x.p75.lcp_ms+"ms, CLS "+x.p75.cls+", TBT "+x.p75.tbt_ms+"ms").join("\n")+"\n");
}
process.exitCode = rows.some(x=>x.status!=="PASS") ? 1 : 0;
