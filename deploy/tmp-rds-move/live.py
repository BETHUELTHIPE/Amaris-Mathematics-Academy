"""TEMPORARY, look-only: does the public live site work, and what does it depend on?"""
import re, time, urllib.request, urllib.error
B = "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site"
def get(u):
    t = time.time()
    try: r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40); return r.status, r.read().decode(errors="replace"), r.headers, r.geturl(), time.time() - t
    except urllib.error.HTTPError as x: return x.code, x.read().decode(errors="replace"), x.headers, u, time.time() - t
    except Exception as x: return type(x).__name__, "", {}, u, time.time() - t
for p in ("/", "/login", "/register", "/courses", "/announcements", "/book-online-live-class", "/pricing", "/request-a-video", "/dashboard", "/health", "/api/auth-state", "/api/monitoring", "/ai-guide"):
    c, b, h, u, s = get(B + p)
    text = re.sub(r"\s+", " ", re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", b, flags=re.S))
    print("LOOK", p, c, u.replace(B, ""), round(s, 1), "s", len(b), re.findall(r"<title>(.*?)</title>", b)[:1], sorted(set(re.findall(r"https://[\w.-]*(?:supabase|onrender|amazonaws|chatgpt|16\.171)[\w.-]*", b + str(h.get("content-security-policy") if h else "")))), re.findall(r"[^.!?]{0,60}(?:unavailable|temporarily|not configured|try again|connection)[^.!?]{0,60}", text, re.I)[:3], b[:160] if p.startswith(("/health", "/api")) else "", flush=True)
for n, ref in (("live", "epkcuseloinygkakxxdu"), ("staging", "atyhhjwwxgzeurnwayay")):
    c, b, *_ = get(f"https://{ref}.supabase.co/auth/v1/health"); print("LOOK sign-in service", n, c, b[:120])
