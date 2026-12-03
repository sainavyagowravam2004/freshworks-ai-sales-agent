import json
from google import genai
from app.core.config import GEMINI_API_KEY, GEMINI_MODEL

client = genai.Client(api_key=GEMINI_API_KEY)


def generate_unique_email_draft(
    template_text: str,
    company_name: str,
    website_url: str,
    contact_email: str,
    verified_facts: list[str],
    active_directives: list[str],
    stage: str = "initial",
) -> dict:
    first_name = contact_email.split("@")[0].capitalize() if "@" in contact_email else "Team"
    prompt = (
        "You are an AI sales copywriter. Follow the workspace goals, skills, and rules strictly.\n"
        "Write a unique email for this lead using ONLY the verified facts below—do not invent anything.\n"
        "Fill placeholders ({first_name}, {company}, {one_fact}) naturally so every email is distinct.\n"
        "End with an unsubscribe line.\n"
        "Return strict JSON with keys: subject (string), body (string), fact_sources (list of objects with 'fact' and 'source_url').\n\n"
        f"Email Stage: {stage} (initial, followup_3d, or followup_7d)\n"
        f"Active Goals/Skills/Rules:\n{json.dumps(active_directives)}\n\n"
        f"Template:\n{template_text}\n\n"
        f"Lead: first_name={first_name}, company={company_name}, website={website_url}\n"
        f"Verified Facts:\n{json.dumps(verified_facts)}"
    )
    resp = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={"response_mime_type": "application/json"},
    )
    try:
        return json.loads(resp.text)
    except Exception:
        fact = verified_facts[0] if verified_facts else f"listed at {website_url}"
        return {
            "subject": f"Quick question for {company_name}",
            "body": f"Hi {first_name},\n\nI saw {fact} for {company_name} and wanted to connect.\n\nReply unsubscribe to opt out.",
            "fact_sources": [{"fact": fact, "source_url": website_url}],
        }
