import { createWriteStream, copyFileSync } from "node:fs";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import assert from "node:assert/strict";
import puppeteer from "./node_modules/lighthouse/node_modules/puppeteer-core/lib/puppeteer/puppeteer-core.js";

const root = process.env.GITHUB_WORKSPACE;
assert.ok(root);
const origin = "http://127.0.0.1";
const pause = (ms) => new Promise(r => setTimeout(r, ms));
const cmsPort = 43451;
const catalog = [
  {value:"chapter_topic",label:"Chapter or topic video",amount:"450.00",currency:"ZAR"},
  {value:"previous_assignment",label:"Previous assignment walkthrough",amount:"450.00",currency:"ZAR"},
  {value:"previous_exam",label:"Previous exam walkthrough",amount:"1800.00",currency:"ZAR"},
  {value:"complete_content",label:"Complete subject content",amount:"1800.00",currency:"ZAR"},
];

let upstream = 0;
const server = createServer((req,res) => {
  if (req.method === "GET" && req.url === "/api/v1/video-requests/packages/") {
    upstream++;
    setTimeout(() => {
      res.writeHead(200, {"Content-Type":"application/json"});
      res.end(JSON.stringify(catalog));
    }, 180);
    return;
  }
  res.writeHead(404);
  res.end();
});
await new Promise(resolve => server.listen(cmsPort,"127.0.0.1",resolve));
const browser = await puppeteer.launch({
  executablePath:process.env.BROWSER_EXECUTABLE, headless:true,
  args:["--no-sandbox","--disable-background-networking","--disable-dev-shm-usage"],
});
try {
  for (const [index,name] of ["baseline","candidate"].entries()) {
    if (name === "candidate") {
      for (const file of ["video-requests.ts","video-request-package-cache.ts"])
        copyFileSync(`${root}/candidate/frontend/lib/${file}`,`lib/${file}`);
    }
    const port = 43452 + index;
    const log = createWriteStream(`${root}/mobile-${name}.log`);
    const child = spawn("npm", ["run","dev","--","--host","127.0.0.1","--port",String(port),"--strictPort"], {
      env:{
        PATH:process.env.PATH, HOME:root, NODE_ENV:"development", E2E_SYNTHETIC_STUDENT:"true",
        CMS_API_URL:`${origin}:${cmsPort}/api/v1`, VITE_CONFIG_NATIVE_IGNORE_WARNING:"true",
        CLOUDFLARE_CF_FETCH_ENABLED:"false"
      },
      detached:true, stdio:["ignore","pipe","pipe"]
    });
    child.stdout.pipe(log); child.stderr.pipe(log);
    try {
      const base = `${origin}:${port}`;
      for (let i=0;;i++) {
        try {
          await fetch(base + "/favicon.ico", {signal:AbortSignal.timeout(2000)});
          break;
        } catch (e) {
          if (i >= 50) throw e;
          await pause(400);
        }
      }
      const page = await browser.newPage();
      await page.setViewport({width:390,height:844,isMobile:true,hasTouch:true,deviceScaleFactor:2});
      await page.setRequestInterception(true);
      page.on("request", req => {
        if (req.url().startsWith(base) || req.url().startsWith("data:")) void req.continue();
        else void req.abort();
      });
      const go = async () => {
        const response=await page.goto(base + "/request-a-video", {waitUntil:"domcontentloaded",timeout:40_000});
        assert.equal(response.status(),200);
        assert.equal(new URL(page.url()).pathname, "/request-a-video");
        await page.waitForSelector("select[name=request_type] option[value=chapter_topic]",{timeout:12_000});
        return page.evaluate(() => ({
          ttfb:performance.getEntriesByType("navigation")[0].responseStart,
          packages:[...document.querySelectorAll("select[name=request_type] option:not([value=''])")].length,
          viewport:window.innerWidth,
          content:document.documentElement.scrollWidth,
        }));
      };
      upstream = 0;
      // Real simultaneous SSR requests through the full frontend, not a fetch stub.
      const burstStart = performance.now();
      await Promise.all(Array.from({length:8}, async () => {
        const response = await fetch(base + "/request-a-video", {signal:AbortSignal.timeout(45_000)});
        assert.equal(response.status,200);
        assert.match(await response.text(), /chapter_topic/);
      }));
      const coldBurstElapsedMs = Math.round(performance.now()-burstStart);
      const coldBurstHits = upstream;
      const cold = await go();
      const coldHits=upstream-coldBurstHits;
      const warm = [];
      for (let i=0;i<7;i++) warm.push(await go());
      const warmHits=upstream-coldHits;
      const ordered=warm.map(x=>x.ttfb).sort((a,b)=>a-b);
      console.log(JSON.stringify({name,coldBurstRequests:8,coldBurstHits,coldBurstElapsedMs,coldHits,warmHits,coldTtfbMs:Math.round(cold.ttfb),warmTtfbMedianMs:Math.round(ordered[3]), viewport:cold.viewport,content:cold.content, packages:cold.packages}));
      await page.close();
    } finally {
      try { process.kill(-child.pid,"SIGTERM"); } catch {}
      log.end();
    }
  }
} finally {
  await browser.close();
  server.close();
}
