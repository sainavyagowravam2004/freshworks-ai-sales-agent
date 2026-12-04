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
    first_name = contact_email.split("@")[0].capitalize() if contact_email and "@" in contact_email else "Team"
    fact = verified_facts[0] if verified_facts else f"your website at {website_url}"
    nl = chr(10)
    prompt = f"""You are an AI sales copywriter. Follow the workspace goals, skills, and rules strictly.
Write a unique email for this lead using ONLY the verified facts below—do not invent anything.
Fill placeholders ({{first_name}}, {{company}}, {{one_fact}}) naturally so every email is distinct.
End with an unsubscribe line.
Return strict JSON object with keys: subject (string), body (string), fact_sources (list of objects with 'fact' and 'source_url').

Email Stage: {stage} (initial, followup_3d, or followup_7d)
Active Goals/Skills/Rules:
{json.dumps(active_directives)}

Template:
{template_text}

Lead: first_name={first_name}, company={company_name}, website={website_url}
Verified Facts:
{json.dumps(verified_facts)}"""
    try:
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        data = json.loads(resp.text)
        if isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict) and data.get("body"):
            return {
                "subject": str(data.get("subject") or f"Quick question for {company_name}"),
                "body": str(data.get("body")),
                "fact_sources": data.get("fact_sources") if isinstance(data.get("fact_sources"), list) else [{"fact": fact, "source_url": website_url}],
            }
    except Exception:
        pass

    stage_subject = {
        "followup_3d": f"Following up on {company_name}",
        "followup_7d": f"Final follow-up for {company_name}",
    }.get(stage, f"Quick question for {company_name}")
    stage_intro = {
        "followup_3d": f"Hi {first_name},{nl}{nl}Just circling back on my earlier note regarding {company_name}. Noticed {fact} and would love to share a quick 10-minute walkthrough.",
        "followup_7d": f"Hi {first_name},{nl}{nl}Sending one last quick note for {company_name}—since {fact}, we can help streamline member bookings right away.",
    }.get(stage, f"Hi {first_name},{nl}{nl}I noticed {fact} at {company_name} and wanted to share a quick idea to help grow bookings.")
    return {
        "subject": stage_subject,
        "body": f"{stage_intro}{nl}{nl}Reply unsubscribe to opt out.",
        "fact_sources": [{"fact": fact, "source_url": website_url}],
    }
