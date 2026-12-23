"""TEMPORARY, look-only: print chapter 1 of the openly licensed Grade 10 textbook and the matching public curriculum pages."""
import io, json, os, re, subprocess, sys, urllib.request, zipfile
import boto3
sys.path.insert(0, "scripts")
from upload_reviewed_curriculum_s3 import inventory
from defusedxml import ElementTree as ET
say = lambda *a: print("BOOK", *a, flush=True)
row = next(r for r in inventory() if (r.get("id") or r.get("entry", {}).get("id")) == "caps-mathematics-10-en-learner-epub")
key = row.get("object_key") or row.get("key"); say(json.dumps({k: v for k, v in row.items() if not isinstance(v, (dict, list))})[:700])
body = boto3.client("s3", region_name="eu-north-1").get_object(Bucket=os.environ["AMARIS_MATH_CURRICULUM_BUCKET"], Key=key)["Body"].read()
z = zipfile.ZipFile(io.BytesIO(body))
names = [n for n in z.namelist() if n.endswith((".xhtml", ".html"))]; say(len(names), names[:12])
hits = [n for n in names if re.search(r"(chapter|ch|/)0*1([^0-9]|$)|0*1[.-]", n)][:14]; say("chapter 1 files", hits)
def text(e):
    t = e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""
    kids = [text(c) + (c.tail or "") for c in e]
    if t == "mfrac" and len(kids) == 2: s = f"({kids[0].strip()})/({kids[1].strip()})"
    elif t == "msup" and len(kids) == 2: s = f"{kids[0].strip()}^{{{kids[1].strip()}}}"
    elif t == "msub" and len(kids) == 2: s = f"{kids[0].strip()}_{{{kids[1].strip()}}}"
    elif t == "msqrt": s = "sqrt(" + "".join(kids).strip() + ")"
    elif t == "img": s = f"[img {e.get('alt') or ''}]"
    else: s = (e.text or "") + "".join(kids)
    return s + ("\n" if t in ("p", "div", "h1", "h2", "h3", "h4", "li", "tr") else "")
out = 0
for n in names:
    raw = z.read(n)
    if b"actoris" not in raw or out > 60000: continue
    t = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text(ET.fromstring(raw))))
    if "Grade 10" in t[:200] or "chapter" in n.lower() or out == 0 or "Factoris" in t:
        say("FILE", n, len(t))
        for l in t.splitlines()[:260]:
            if l.strip(): print("TXT", l.strip()[:900])
        out += len(t)
url = json.load(open("docs/curriculum/school-textbook-crosswalk-20261214.json"))["scopes"][0]["policy"]
for u in (url, "https://www.education.gov.za/Portals/0/CD/National%20Curriculum%20Statements%20and%20Vocational/CAPS%20FET%20_%20MATHEMATICS%20_%20GR%2010-12%20_%20Web_1133.pdf"):
    try:
        pdf = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=50).read()
        open("/tmp/p.pdf", "wb").write(pdf); say("POLICY", len(pdf), pdf[:5])
        from pypdf import PdfReader
        r = PdfReader("/tmp/p.pdf"); say("pages", len(r.pages))
        k = 0
        for i, p in enumerate(r.pages):
            t = p.extract_text() or ""
            if re.search(r"algebraic expressions", t, re.I) and k < 5:
                k += 1; say("PAGE", i + 1)
                for l in t.splitlines()[:90]: print("TXT", l[:300])
    except Exception as e: say("POLICY", type(e).__name__, str(e)[:120])
