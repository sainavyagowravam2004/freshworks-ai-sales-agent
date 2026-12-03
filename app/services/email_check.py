import re
import httpx
import dns.resolver
from bs4 import BeautifulSoup

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
EMAIL_FINDER = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
ROLE_PREFIXES = {"info@", "contact@", "support@", "admin@", "sales@", "hello@", "care@", "help@"}


def extract_email_with_source(website_url: str, fallback_email: str = "") -> tuple[str, str]:
    base = (website_url or "").rstrip("/")
    if base:
        for suffix in ["/contact", "/contact-us", "/about", ""]:
            url = f"{base}{suffix}"
            try:
                r = httpx.get(url, timeout=3.5, follow_redirects=True)
                if r.status_code < 400 and r.text:
                    soup = BeautifulSoup(r.text, "html.parser")
                    for a in soup.find_all("a", href=True):
                        if a["href"].lower().startswith("mailto:"):
                            addr = a["href"].split(":", 1)[1].split("?")[0].strip().lower()
                            if EMAIL_REGEX.match(addr):
                                return addr, f"website_contact_page ({url})"
                    found = EMAIL_FINDER.findall(soup.get_text(" "))
                    for cand in found:
                        c = cand.strip().lower()
                        if EMAIL_REGEX.match(c) and not c.endswith((".png", ".jpg", ".svg", ".webp")):
                            return c, f"website_contact_page ({url})"
            except Exception:
                continue
    fb = (fallback_email or "").strip().lower()
    return fb, "saved_fallback (no email found on website)"


def extract_email_from_website(website_url: str, fallback_email: str = "") -> str:
    email_addr, _ = extract_email_with_source(website_url, fallback_email)
    return email_addr


def verify_email_plain_code(email: str) -> str:
    addr = (email or "").strip().lower()
    if not addr or not EMAIL_REGEX.match(addr):
        return "invalid"
    domain = addr.split("@", 1)[1]
    try:
        answers = dns.resolver.resolve(domain, "MX")
        if not answers:
            return "invalid"
    except Exception:
        return "invalid"
    if any(addr.startswith(prefix) for prefix in ROLE_PREFIXES):
        return "risky"
    return "verified"
