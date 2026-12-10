const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");

const script = readFileSync(require("node:path").join(__dirname, "../content/static/content/admin-course-media.js"), "utf8");
const MiB = 1024 * 1024;

function harness({ size = 180 * MiB, stall = false, failOnce = false } = {}) {
  const methods = [], slices = [], puts = [];
  const element = (properties = {}) => ({
    ...properties,
    events: {},
    addEventListener(event, listener) { this.events[event] = listener; },
    fire(event) { return this.events[event]?.({ preventDefault() { } }); },
  });
  const file = { name: "test.mp4", size, slice(a, b) { slices.push([a, b]); return { size: b - a }; } };
  const field = element({ files: [file] }), start = element(), cancel = element(), meter = element(), status = element();
  const form = element({ elements: {
    provider: element({ value: "s3" }),
    upload_ticket: element({ value: "" }),
    title: { value: "Test" },
    csrfmiddlewaretoken: { value: "csrf" },
  } });
  const controls = {
    dataset: { s3: "yes", vimeo: "no", asset: "stub", url: "/admin/video-assist" },
    closest() { return form; },
    querySelector(selector) {
      return { "input[type=file]": field, "[data-upload-start]": start, "[data-upload-cancel]": cancel,
        "[data-upload-status]": status, progress: meter }[selector];
    },
  };
  let ready;
  class XHR {
    upload = {};
    open(method, url) { assert.equal(method, "PUT"); this.url = url; }
    setRequestHeader() { }
    abort() { this.onabort(); }
    send(body) {
      puts.push({ url: this.url, size: body.size });
      if (stall) return;
      this.status = failOnce && puts.length === 1 ? 503 : 200;
      this.onload();
    }
  }
  const context = {
    document: { querySelector() { return controls; }, addEventListener(_, cb) { ready = cb; } },
    XMLHttpRequest: XHR,
    setTimeout(cb) { queueMicrotask(cb); },
    fetch: async (url, options) => {
      assert.equal(url, "/admin/video-assist");
      assert.equal(options.headers["X-CSRFToken"], "csrf");
      const data = JSON.parse(options.body);
      assert.equal(data.provider, "s3");
      methods.push(data);
      let result;
      switch (data.action) {
        case "start": result = { url: "https://s3.example/single", headers: {}, ticket: "legacy-save" }; break;
        case "multipart_start": result = { ticket: "part-session", part_size: 64 * MiB, part_count: Math.ceil(size / (64 * MiB)) }; break;
        case "multipart_sign": result = { parts: [{ part_number: data.numbers[0], url: "https://s3.example/part/" + data.numbers[0] }] }; break;
        case "multipart_complete": result = { ticket: "ready-to-save" }; break;
        case "multipart_cancel": result = {}; break;
        default: assert.fail(data.action);
      }
      return { ok: true, json: async () => result };
    },
  };
  vm.runInNewContext(script, context);
  ready();
  return { start, cancel, status, meter, form, methods, slices, puts };
}

test("large S3 admin video streams bounded File slices, retries failed part and receives only a final save ticket", async () => {
  const x = harness({ failOnce: true });
  await x.start.fire("click");
  assert.deepEqual(x.slices, [[0,64*MiB],[64*MiB,128*MiB],[128*MiB,180*MiB]]);
  assert.deepEqual(x.puts.map(p => p.size), [64*MiB,64*MiB,64*MiB,52*MiB]);
  assert.deepEqual(x.methods.map(m => m.action), [
    "multipart_start", "multipart_sign", "multipart_sign", "multipart_sign", "multipart_sign", "multipart_complete",
  ]);
  const complete = x.methods.at(-1);
  assert.deepEqual(Object.keys(complete).sort(), ["action","asset","provider","ticket"].sort());
  assert.equal(x.form.elements.upload_ticket.value, "ready-to-save");
  assert.equal(x.meter.value, 100);
  assert.equal(x.cancel.hidden, true);
});

test("small S3 admin video keeps its existing direct single PUT path", async () => {
  const x = harness({ size: 12 });
  await x.start.fire("click");
  assert.deepEqual(x.methods.map(m => m.action), ["start"]);
  assert.deepEqual(x.puts, [{ url:"https://s3.example/single", size: 12 }]);
  assert.equal(x.form.elements.upload_ticket.value, "legacy-save");
});

test("cancel aborts an active part and prevents completion or save ticket issuance", async () => {
  const x = harness({ stall: true });
  const attempting = x.start.fire("click");
  for (let i=0; i<10 && !x.puts.length; i++) await new Promise(setImmediate);
  assert.equal(x.puts.length, 1);
  await x.cancel.fire("click");
  await attempting;
  assert.equal(x.methods.at(-1).action, "multipart_cancel");
  assert.equal(x.form.elements.upload_ticket.value, "");
  assert.match(x.status.textContent, /canceled/i);
});