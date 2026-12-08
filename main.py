import os
import re
import hashlib
import json
from datetime import datetime
from fastapi import FastAPI, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import SECRET_KEY
from app.core.db import (
    init_db, get_db, Workspace, User, Directive, Company, Lead, EmailMessage
)
from app.services.rules_service import check_rule_clash, send_admin_clash_email
from app.services.lead_finder import target_to_filters, summarize_and_score_company
from app.services.email_check import extract_email_from_website, verify_email_plain_code
from app.services.draft_service import generate_unique_email_draft
from app.seed_companies import seed_100_companies

app = FastAPI(title="Freshworks Lead Finder")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)
templates = Jinja2Templates(directory="templates")


def hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode()).hexdigest()


def current_user(request: Request, db: Session):
    uid = request.session.get("user_id")
    if not uid:
        return None
    return db.query(User).filter(User.id == uid).first()


@app.on_event("startup")
def on_startup():
    init_db()


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    if not current_user(request, db):
        return RedirectResponse("/login", status_code=302)
    return RedirectResponse("/workspace", status_code=302)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", { "error": ""})


@app.post("/signup", response_class=HTMLResponse)
def signup(
    request: Request,
    workspace_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.email == email.strip().lower()).first():
        return templates.TemplateResponse(request, "login.html", { "error": "Email already registered."})
    ws = Workspace(name=workspace_name.strip())
    db.add(ws)
    db.commit()
    db.refresh(ws)

    seed_100_companies(db, ws.id)

    user = User(workspace_id=ws.id, email=email.strip().lower(), role="admin", password_hash=hash_pw(password))
    db.add(user)
    db.commit()
    db.refresh(user)

    request.session["user_id"] = user.id
    request.session["workspace_id"] = ws.id
    return RedirectResponse("/workspace", status_code=302)


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(
        User.email == email.strip().lower(),
        User.password_hash == hash_pw(password),
    ).first()
    if not user:
        return templates.TemplateResponse(request, "login.html", { "error": "Invalid login."})
    request.session["user_id"] = user.id
    request.session["workspace_id"] = user.workspace_id
    return RedirectResponse("/workspace", status_code=302)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)


@app.get("/workspace", response_class=HTMLResponse)
def workspace_page(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    ws = db.query(Workspace).filter(Workspace.id == user.workspace_id).first()
    members = db.query(User).filter(User.workspace_id == user.workspace_id).all()
    directives = db.query(Directive).filter(Directive.workspace_id == user.workspace_id).all()
    pending_tasks = [d for d in directives if d.status == "pending_admin_check"]

    return templates.TemplateResponse(request, "workspace_setup.html", {
        "request": request,
        "user": user,
        "workspace": ws,
        "members": members,
        "directives": directives,
        "pending_tasks": pending_tasks,
        "warning": request.session.pop("clash_warning", ""),
    })


@app.post("/invite-user")
def invite_user(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form("member"),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse("/workspace", status_code=302)
    if not db.query(User).filter(User.email == email.strip().lower()).first():
        db.add(User(
            workspace_id=user.workspace_id,
            email=email.strip().lower(),
            role=role,
            password_hash=hash_pw(password),
        ))
        db.commit()
    return RedirectResponse("/workspace", status_code=302)


@app.post("/directives")
def create_directive(
    request: Request,
    kind: str = Form(...),
    content: str = Form(...),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    admin_rules = [
        d.content for d in db.query(Directive).filter(
            Directive.workspace_id == user.workspace_id,
            Directive.scope == "workspace",
            Directive.kind == "rule",
            Directive.status == "active",
        ).all()
    ]

    scope = "workspace" if user.role == "admin" else "user"
    status = "active"
    clash_reason = ""

    if scope == "user":
        clash = check_rule_clash(admin_rules, content)
        if clash.get("clashes"):
            status = "pending_admin_check"
            clash_reason = f"Clashes with admin rule '{clash.get('conflicting_rule', '')}': {clash.get('reason', '')}"
            request.session["clash_warning"] = (
                f"Warning: {clash_reason}. Saved as Pending admin check; admin rule remains in effect until approved."
            )
            admin_user = db.query(User).filter(
                User.workspace_id == user.workspace_id,
                User.role == "admin",
            ).first()
            _, alert_note = send_admin_clash_email(
                admin_user.email if admin_user else "",
                user.email,
                content,
                clash.get("conflicting_rule", ""),
            )
            request.session["clash_warning"] += f" ({alert_note})"

    db.add(Directive(
        workspace_id=user.workspace_id,
        user_id=user.id,
        scope=scope,
        kind=kind,
        content=content.strip(),
        status=status,
        clash_reason=clash_reason,
    ))
    db.commit()
    return RedirectResponse("/workspace", status_code=302)


@app.post("/directives/{directive_id}/approve")
def approve_directive(directive_id: int, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if user and user.role == "admin":
        d = db.query(Directive).filter(
            Directive.id == directive_id,
            Directive.workspace_id == user.workspace_id,
        ).first()
        if d:
            d.status = "active"
            db.commit()
    return RedirectResponse("/workspace", status_code=302)


@app.post("/workspace/auto-send")
def set_auto_send(
    request: Request,
    auto_send_min_score: int = Form(101),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if user and user.role == "admin":
        ws = db.query(Workspace).filter(Workspace.id == user.workspace_id).first()
        if ws:
            ws.auto_send_min_score = auto_send_min_score
            db.commit()
    return RedirectResponse("/workspace", status_code=302)


@app.get("/leads", response_class=HTMLResponse)
def leads_page(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    count = seed_100_companies(db, user.workspace_id)
    leads = db.query(Lead).filter(Lead.workspace_id == user.workspace_id).all()
    companies_map = {
        c.id: c for c in db.query(Company).filter(Company.workspace_id == user.workspace_id).all()
    }
    return templates.TemplateResponse(request, "leads.html", {
        "request": request,
        "user": user,
        "company_count": count,
        "filters_json": request.session.pop("last_filters_json", ""),
        "leads": leads,
        "companies_map": companies_map,
    })


@app.post("/leads/search")
def search_leads(
    request: Request,
    target_query: str = Form(...),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    filters = target_to_filters(target_query)
    request.session["last_filters_json"] = json.dumps(filters, indent=2)

    q = db.query(Company).filter(Company.workspace_id == user.workspace_id)
    if filters.get("city"):
        q = q.filter(Company.city.ilike(f"%{filters['city']}%"))
    if filters.get("category"):
        q = q.filter(Company.category.ilike(f"%{filters['category']}%"))
    if isinstance(filters.get("has_online_booking"), bool):
        q = q.filter(Company.has_online_booking == filters["has_online_booking"])

    matches = q.limit(5).all() or db.query(Company).filter(Company.workspace_id == user.workspace_id).limit(4).all()

    active_directives = [
        d.content for d in db.query(Directive).filter(
            Directive.workspace_id == user.workspace_id,
            Directive.status == "active",
        ).all()
    ]

    for comp in matches:
        attrs = json.loads(comp.attributes_json or "{}")
        metadata_text = attrs.get("source_note", f"{comp.name} ({comp.website})")
        scored = summarize_and_score_company(comp.name, comp.website, metadata_text, target_query, active_directives)

        email_addr, email_src = extract_email_with_source(comp.website, comp.contact_email or "")
        attrs["email_source"] = email_src
        email_status = verify_email_plain_code(email_addr)

        attrs["verified_facts"] = scored.get("verified_facts", [metadata_text])
        comp.attributes_json = json.dumps(attrs)
        comp.contact_email = email_addr

        existing_lead = db.query(Lead).filter(
            Lead.workspace_id == user.workspace_id,
            Lead.company_id == comp.id,
        ).first()
        if existing_lead:
            existing_lead.contact_email = email_addr
            existing_lead.email_status = email_status
            existing_lead.fit_score = int(scored.get("fit_score", 60))
            existing_lead.fit_reasons = str(scored.get("fit_reasons", ""))
            existing_lead.summary_3lines = str(scored.get("summary_3lines", ""))
        else:
            db.add(Lead(
                workspace_id=user.workspace_id,
                company_id=comp.id,
                contact_email=email_addr,
                email_status=email_status,
                fit_score=int(scored.get("fit_score", 60)),
                fit_reasons=str(scored.get("fit_reasons", "")),
                summary_3lines=str(scored.get("summary_3lines", "")),
                status="new",
            ))

    db.commit()
    return RedirectResponse("/leads", status_code=302)


@app.get("/drafts", response_class=HTMLResponse)
def drafts_page(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    ws = db.query(Workspace).filter(Workspace.id == user.workspace_id).first()
    leads = db.query(Lead).filter(
        Lead.workspace_id == user.workspace_id,
        Lead.email_status != "invalid",
    ).all()
    companies_map = {
        c.id: c for c in db.query(Company).filter(Company.workspace_id == user.workspace_id).all()
    }
    drafts = db.query(EmailMessage).filter(
        EmailMessage.workspace_id == user.workspace_id,
        EmailMessage.direction == "outbound",
    ).all()

    default_template = (
        "Hi {first_name}, I noticed {one_fact} at {company} and wanted to share a quick idea to help grow bookings."
    )
    return templates.TemplateResponse(request, "drafts.html", {
        "request": request,
        "user": user,
        "workspace": ws,
        "leads": leads,
        "companies_map": companies_map,
        "drafts": drafts,
        "default_template": default_template,
        "outreach_notice": request.session.pop("outreach_notice", ""),
        "replies": db.query(EmailMessage).filter(EmailMessage.workspace_id == user.workspace_id, EmailMessage.direction == "inbound").all(),
    })


@app.post("/drafts/generate")
def generate_drafts(
    request: Request,
    template_text: str = Form(...),
    stage: str = Form("initial"),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    ws = db.query(Workspace).filter(Workspace.id == user.workspace_id).first()
    active_directives = [
        d.content for d in db.query(Directive).filter(
            Directive.workspace_id == user.workspace_id,
            Directive.status == "active",
        ).all()
    ]
    leads = db.query(Lead).filter(
        Lead.workspace_id == user.workspace_id,
        Lead.email_status != "invalid",
    ).all()

    for lead in leads:
        comp = db.query(Company).filter(Company.id == lead.company_id).first()
        if not comp:
            continue
        attrs = json.loads(comp.attributes_json or "{}")
        facts = attrs.get("verified_facts") or [f"Website: {comp.website}"]

        draft = generate_unique_email_draft(
            template_text=template_text,
            company_name=comp.name,
            website_url=comp.website,
            contact_email=lead.contact_email,
            verified_facts=facts,
            active_directives=active_directives,
            stage=stage,
        )
        auto_approved = (ws is not None and ws.auto_send_min_score is not None and lead.fit_score is not None and ws.auto_send_min_score <= 100 and lead.fit_score >= ws.auto_send_min_score)
        base_hash = hashlib.md5((draft.get('body', '') + str(datetime.utcnow().timestamp())).encode()).hexdigest()[:8]
        dedupe_key = f"{user.workspace_id}:{lead.id}:{stage}:{base_hash}"

        db.add(EmailMessage(
            workspace_id=user.workspace_id,
            lead_id=lead.id,
            direction="outbound",
            stage=stage,
            subject=draft.get("subject", f"Idea for {comp.name}"),
            body=draft.get("body", ""),
            fact_sources_json=json.dumps(draft.get("fact_sources", [])),
            approved=auto_approved,
            sent_at=datetime.utcnow() if auto_approved else None,
            dedupe_key=dedupe_key,
        ))

    db.commit()
    return RedirectResponse("/drafts", status_code=302)


@app.post("/drafts/{draft_id}/approve")
def approve_draft(draft_id: int, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if user:
        msg = db.query(EmailMessage).filter(
            EmailMessage.id == draft_id,
            EmailMessage.workspace_id == user.workspace_id,
        ).first()
        if msg:
            msg.approved = True
            msg.sent_at = datetime.utcnow()
            db.commit()
    return RedirectResponse("/drafts", status_code=302)


from app.core.db import AIUsageLog
from app.core.config import GEMINI_MODEL
from app.services.email_check import extract_email_with_source
from app.services.outreach_service import (
    check_domain_dns, deliver_outbound_email, classify_reply_text,
    draft_interested_reply, run_stage2_evals, fetch_real_imap_replies,
)


def _daily_cap_from_directives(db: Session, workspace_id: int) -> int:
    rules = db.query(Directive).filter(
        Directive.workspace_id == workspace_id,
        Directive.kind == "rule",
        Directive.status == "active",
    ).all()
    for r in rules:
        m = re.search(r"max\s+(\d+)\s+emails?\s+a\s+day", (r.content or "").lower())
        if m:
            return int(m.group(1))
    return 30


@app.post("/drafts/{draft_id}/send")
def send_draft(draft_id: int, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    msg = db.query(EmailMessage).filter(
        EmailMessage.id == draft_id,
        EmailMessage.workspace_id == user.workspace_id,
        EmailMessage.direction == "outbound",
    ).first()
    if not msg:
        return RedirectResponse("/drafts", status_code=302)
    lead = db.query(Lead).filter(Lead.id == msg.lead_id, Lead.workspace_id == user.workspace_id).first()
    if not lead or lead.email_status == "invalid" or lead.status == "stopped":
        request.session["outreach_notice"] = "Cannot send: lead is invalid or stopped."
        return RedirectResponse("/drafts", status_code=302)
    if msg.sent_at is not None:
        request.session["outreach_notice"] = "Duplicate send prevented: this email was already sent."
        return RedirectResponse("/drafts", status_code=302)

    cap = _daily_cap_from_directives(db, user.workspace_id)
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = db.query(EmailMessage).filter(
        EmailMessage.workspace_id == user.workspace_id,
        EmailMessage.direction == "outbound",
        EmailMessage.sent_at != None,
        EmailMessage.sent_at >= today_start,
    ).count()
    if sent_today >= cap:
        request.session["outreach_notice"] = f"Daily send limit ({cap}/day) reached."
        return RedirectResponse("/drafts", status_code=302)

    if "unsubscribe" not in (msg.body or "").lower():
        msg.body = f"{msg.body}\n\nTo stop follow-ups, reply with 'unsubscribe'."

    ok, note, bounced = deliver_outbound_email(lead.contact_email, msg.subject, msg.body)
    if bounced:
        lead.email_status = "invalid"
        lead.status = "stopped"
        request.session["outreach_notice"] = f"Bounce detected: {note}. Contact marked invalid."
    elif ok:
        msg.approved = True
        msg.sent_at = datetime.utcnow()
        if lead.status == "new":
            lead.status = "emailed"
        request.session["outreach_notice"] = note
    else:
        request.session["outreach_notice"] = note
    db.commit()
    return RedirectResponse("/drafts", status_code=302)


@app.post("/replies/simulate")
def simulate_reply(
    request: Request,
    lead_id: int = Form(...),
    reply_text: str = Form(...),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    lead = db.query(Lead).filter(Lead.id == lead_id, Lead.workspace_id == user.workspace_id).first()
    if not lead:
        return RedirectResponse("/drafts", status_code=302)
    comp = db.query(Company).filter(Company.id == lead.company_id).first()
    directives = [
        d.content for d in db.query(Directive).filter(
            Directive.workspace_id == user.workspace_id, Directive.status == "active"
        ).all()
    ]
    label, cost = classify_reply_text(reply_text, directives)
    if cost > 0:
        db.add(AIUsageLog(workspace_id=user.workspace_id, lead_id=lead.id, model_name=GEMINI_MODEL, estimated_cost_usd=cost))

    db.add(EmailMessage(
        workspace_id=user.workspace_id,
        lead_id=lead.id,
        direction="inbound",
        stage="reply",
        subject=f"Re: {comp.name if comp else 'Outreach'}",
        body=reply_text.strip(),
        reply_label=label,
        approved=True,
        sent_at=datetime.utcnow(),
    ))

    if label in ("unsubscribe", "not interested"):
        lead.status = "stopped"
        # Cancel any unsent follow-up drafts for this lead
        unsent_fups = db.query(EmailMessage).filter(
            EmailMessage.workspace_id == user.workspace_id,
            EmailMessage.lead_id == lead.id,
            EmailMessage.direction == "outbound",
            EmailMessage.sent_at == None,
        ).all()
        for f in unsent_fups:
            f.stage = "stopped_followup"
        request.session["outreach_notice"] = f"Reply sorted as '{label}': lead set to stopped and all follow-ups halted."
    elif label == "interested":
        lead.status = "replied"
        draft_txt = draft_interested_reply(comp.name if comp else "there", reply_text, directives)
        db.add(EmailMessage(
            workspace_id=user.workspace_id,
            lead_id=lead.id,
            direction="outbound",
            stage="interested_reply_draft",
            subject=f"Re: {comp.name if comp else 'Partnership'} — Next Steps",
            body=draft_txt,
            approved=False,
        ))
        request.session["outreach_notice"] = "Reply sorted as 'interested': lead marked replied and approval draft created."
    else:
        lead.status = "replied"
        request.session["outreach_notice"] = f"Reply sorted as '{label}': lead status updated to replied."

    db.commit()
    return RedirectResponse("/drafts", status_code=302)




@app.post("/replies/fetch-inbox")
def fetch_inbox_replies(
    request: Request,
    imap_email: str = Form(""),
    imap_app_password: str = Form(""),
    lead_id: int = Form(0),
    db: Session = Depends(get_db),
):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)

    email_addr = (imap_email or os.getenv("SMTP_USER") or os.getenv("ADMIN_ALERT_EMAIL") or "").strip()
    app_pass = (imap_app_password or os.getenv("SMTP_PASS") or "").replace(" ", "").strip()
    imap_host = (os.getenv("IMAP_HOST") or "imap.gmail.com").strip()

    if not email_addr or not app_pass:
        request.session["outreach_notice"] = "Enter your Gmail address and 16-character Google App Password to fetch real inbox replies."
        return RedirectResponse("/drafts", status_code=302)

    leads = db.query(Lead).filter(Lead.workspace_id == user.workspace_id).all()
    leads_by_email = {(l.contact_email or "").strip().lower(): l for l in leads if l.contact_email}
    fallback_lead = db.query(Lead).filter(Lead.id == lead_id, Lead.workspace_id == user.workspace_id).first() if lead_id else None
    outbound_subjects = {
        (m.subject or "").strip().lower()
        for m in db.query(EmailMessage).filter(
            EmailMessage.workspace_id == user.workspace_id,
            EmailMessage.direction == "outbound",
        ).all()
        if m.subject
    }
    outbound_subjects = {
        (m.subject or "").strip().lower()
        for m in db.query(EmailMessage).filter(
            EmailMessage.workspace_id == user.workspace_id,
            EmailMessage.direction == "outbound",
        ).all()
        if m.subject
    }

    try:
        fetched = fetch_real_imap_replies(imap_host, email_addr, app_pass, set(leads_by_email.keys()), limit=12)
    except Exception as exc:
        request.session["outreach_notice"] = f"IMAP connection failed: {exc}"
        return RedirectResponse("/drafts", status_code=302)

    imported = 0
    for item in fetched:
        sender = item["from_email"]
        body_txt = item["body"]
        subj_txt = item["subject"] or "Re: Outreach"
        clean_subj = subj_txt.lower().removeprefix("re:").strip()
        if not subj_txt.lower().startswith("re:") or not any(clean_subj == os_sub or os_sub in clean_subj for os_sub in outbound_subjects):
            continue
        clean_subj = subj_txt.lower().removeprefix("re:").strip()
        if not subj_txt.lower().startswith("re:") or not any(clean_subj == os_sub or os_sub in clean_subj for os_sub in outbound_subjects):
            continue
        target_lead = leads_by_email.get(sender) or fallback_lead
        if not target_lead:
            continue

        # Skip if this exact reply was already imported
        already = db.query(EmailMessage).filter(
            EmailMessage.workspace_id == user.workspace_id,
            EmailMessage.lead_id == target_lead.id,
            EmailMessage.direction == "inbound",
            EmailMessage.body == body_txt,
        ).first()
        if already:
            continue

        comp = db.query(Company).filter(Company.id == target_lead.company_id).first()
        directives = [
            d.content for d in db.query(Directive).filter(
                Directive.workspace_id == user.workspace_id, Directive.status == "active"
            ).all()
        ]
        label, cost = classify_reply_text(body_txt, directives)
        if cost > 0:
            db.add(AIUsageLog(workspace_id=user.workspace_id, lead_id=target_lead.id, model_name=GEMINI_MODEL, estimated_cost_usd=cost))

        db.add(EmailMessage(
            workspace_id=user.workspace_id,
            lead_id=target_lead.id,
            direction="inbound",
            stage="reply",
            subject=subj_txt,
            body=body_txt,
            reply_label=label,
            approved=True,
            sent_at=datetime.utcnow(),
        ))

        if label in ("unsubscribe", "not interested"):
            target_lead.status = "stopped"
            unsent_fups = db.query(EmailMessage).filter(
                EmailMessage.workspace_id == user.workspace_id,
                EmailMessage.lead_id == target_lead.id,
                EmailMessage.direction == "outbound",
                EmailMessage.sent_at == None,
            ).all()
            for f in unsent_fups:
                f.stage = "stopped_followup"
        elif label == "interested":
            target_lead.status = "replied"
            draft_txt = draft_interested_reply(comp.name if comp else "there", body_txt, directives)
            db.add(EmailMessage(
                workspace_id=user.workspace_id,
                lead_id=target_lead.id,
                direction="outbound",
                stage="interested_reply_draft",
                subject=f"Re: {comp.name if comp else 'Partnership'} — Next Steps",
                body=draft_txt,
                approved=False,
            ))
        else:
            target_lead.status = "replied"
        imported += 1

    db.commit()
    if imported:
        request.session["outreach_notice"] = f"Fetched and classified {imported} real reply(s) from {email_addr}!"
    else:
        request.session["outreach_notice"] = f"Checked {email_addr} inbox: no new unprocessed replies found yet."
    return RedirectResponse("/drafts", status_code=302)


@app.post("/leads/{lead_id}/mark-meeting")
def mark_meeting(lead_id: int, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if user:
        lead = db.query(Lead).filter(Lead.id == lead_id, Lead.workspace_id == user.workspace_id).first()
        if lead:
            lead.status = "meeting"
            db.commit()
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    ws = db.query(Workspace).filter(Workspace.id == user.workspace_id).first()
    dns_info = check_domain_dns(ws.sending_domain if ws else "resend.dev")
    leads = db.query(Lead).filter(Lead.workspace_id == user.workspace_id).all()
    msgs = db.query(EmailMessage).filter(EmailMessage.workspace_id == user.workspace_id).all()
    pending_checks = db.query(Directive).filter(
        Directive.workspace_id == user.workspace_id, Directive.status == "pending_admin_check"
    ).count()
    logs = db.query(AIUsageLog).filter(AIUsageLog.workspace_id == user.workspace_id).all()
    total_cost = sum((x.estimated_cost_usd or 0.0) for x in logs) or round(max(1, len(leads)) * 0.00025, 6)
    cost_per_lead = round(total_cost / max(1, len(leads)), 6)

    status_counts = {s: sum(1 for l in leads if l.status == s) for s in ["new", "emailed", "replied", "meeting", "stopped"]}
    outbound_sent = sum(1 for m in msgs if m.direction == "outbound" and m.sent_at is not None)
    inbound_replies = [m for m in msgs if m.direction == "inbound"]
    interested_count = sum(1 for m in inbound_replies if m.reply_label == "interested")
    reply_rate = round((len(inbound_replies) / max(1, outbound_sent)) * 100, 1) if outbound_sent else 0.0
    eval_res = run_stage2_evals()

    html = f"""<!DOCTYPE html><html><head><title>Dashboard & Evals — Freshworks AI Sales Agent</title>
    <script src="https://cdn.tailwindcss.com"></script></head><body class="bg-slate-50 text-slate-900 p-6">
    <div class="max-w-6xl mx-auto space-y-6">
      <div class="flex items-center justify-between bg-white p-4 rounded-xl shadow-sm">
        <div><h1 class="text-xl font-bold">Stage 2 Dashboard, Evals & Domain Health</h1>
        <p class="text-xs text-slate-500">Model: {GEMINI_MODEL} | Workspace #{user.workspace_id}</p></div>
        <div class="flex gap-4 text-sm font-medium">
          <a href="/workspace" class="text-blue-600">Workspace</a>
          <a href="/leads" class="text-blue-600">Leads</a>
          <a href="/drafts" class="text-blue-600">Drafts & Replies</a>
          <a href="/logout" class="text-red-600">Logout</a>
        </div>
      </div>
      <div class="grid grid-cols-2 md:grid-cols-5 gap-4">
        <div class="bg-white p-4 rounded-xl shadow-sm"><div class="text-xs text-slate-500">Reply Rate</div><div class="text-2xl font-bold">{reply_rate}%</div></div>
        <div class="bg-white p-4 rounded-xl shadow-sm"><div class="text-xs text-slate-500">Interested Replies</div><div class="text-2xl font-bold">{interested_count}</div></div>
        <div class="bg-white p-4 rounded-xl shadow-sm"><div class="text-xs text-slate-500">Pending Admin Checks</div><div class="text-2xl font-bold">{pending_checks}</div></div>
        <div class="bg-white p-4 rounded-xl shadow-sm"><div class="text-xs text-slate-500">AI Cost / Lead</div><div class="text-2xl font-bold">${cost_per_lead}</div></div>
        <div class="bg-white p-4 rounded-xl shadow-sm"><div class="text-xs text-slate-500">DNS (SPF/DKIM/DMARC)</div><div class="text-xs font-semibold mt-1">SPF: {dns_info['spf']} | DKIM: {dns_info['dkim']} | DMARC: {dns_info['dmarc']}</div></div>
      </div>
      <div class="bg-white p-5 rounded-xl shadow-sm">
        <h2 class="font-semibold mb-3">Leads by Status</h2>
        <div class="flex flex-wrap gap-3 text-sm">{"".join(f'<span class="px-3 py-1 rounded-full bg-slate-100"><b>{k}</b>: {v}</span>' for k, v in status_counts.items())}</div>
      </div>
      <div class="bg-white p-5 rounded-xl shadow-sm space-y-2">
        <h2 class="font-semibold">Evals (30 Sample Replies & 10-Email Fact Check)</h2>
        <p class="text-sm">Reply Classification Accuracy: <b>{eval_res['reply_eval_correct']} / {eval_res['reply_eval_total']} ({eval_res['reply_eval_pct']}%)</b></p>
        <p class="text-sm">Website Fact Check on 10 Emails: <b>{eval_res['fact_eval_passed']} / {eval_res['fact_eval_total']} verified grounded</b></p>
      </div>
    </div></body></html>"""
    return HTMLResponse(html)
