"""TEMPORARY, look-only: pictures of the factorisation section of the openly licensed (CC BY 3.0) Grade 10 textbook."""
import base64, io, os, sys, zipfile
import boto3
from PIL import Image
from playwright.sync_api import sync_playwright
sys.path.insert(0, "scripts")
from upload_reviewed_curriculum_s3 import inventory
row = next(r for r in inventory()[0] if r["id"] == "caps-mathematics-10-en-learner-epub")
body = boto3.client("s3", region_name="eu-north-1").get_object(Bucket=os.environ["AMARIS_MATH_CURRICULUM_BUCKET"], Key=row["object_key"])["Body"].read()
print("BOOK sha256", row["expected_sha256"])
os.makedirs("/tmp/epub", exist_ok=True)
zipfile.ZipFile(io.BytesIO(body)).extractall("/tmp/epub")
with sync_playwright() as p:
    page = p.chromium.launch().new_page(viewport={"width": 760, "height": 1000})
    page.goto("file:///tmp/epub/OPS/xhtml/maths10/01-algebraic-expressions-06.cnxmlplus.html"); page.wait_for_timeout(2500)
    page.screenshot(path="/tmp/all.png", full_page=True)
im = Image.open("/tmp/all.png").convert("L"); print("BOOK size", im.size)
n = 0
for y in range(0, min(im.height, 26000), 1500):
    part = im.crop((0, y, im.width, min(y + 1500, im.height))).quantize(8)
    b = io.BytesIO(); part.save(b, "PNG", optimize=True); s = base64.b64encode(b.getvalue()).decode()
    for i in range(0, len(s), 3000): print(f"PIC{n:02d}", s[i:i + 3000])
    n += 1
print("BOOK parts", n)
