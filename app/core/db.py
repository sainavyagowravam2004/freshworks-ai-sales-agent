from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, String, Text, Boolean, DateTime, Float, ForeignKey
)
from sqlalchemy.orm import declarative_base, sessionmaker
from app.core.config import DATABASE_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Workspace(Base):
    __tablename__ = "workspaces"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    sending_domain = Column(String(200), default="resend.dev")
    spf_status = Column(String(20), default="present")
    dkim_status = Column(String(20), default="present")
    dmarc_status = Column(String(20), default="missing")
    auto_send_min_score = Column(Integer, default=101)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    email = Column(String(200), unique=True, nullable=False)
    role = Column(String(20), default="admin")
    password_hash = Column(String(255), nullable=False)


class Directive(Base):
    __tablename__ = "directives"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    scope = Column(String(20), default="workspace")
    kind = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    status = Column(String(30), default="active")
    clash_reason = Column(Text, default="")


class Company(Base):
    __tablename__ = "companies"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    website = Column(String(500), nullable=False)
    city = Column(String(100), default="")
    category = Column(String(100), default="")
    has_online_booking = Column(Boolean, default=False)
    contact_email = Column(String(255), default="")
    attributes_json = Column(Text, default="{}")


class Lead(Base):
    __tablename__ = "leads"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False)
    contact_email = Column(String(255), default="")
    email_status = Column(String(20), default="invalid")
    fit_score = Column(Integer, default=0)
    fit_reasons = Column(Text, default="")
    summary_3lines = Column(Text, default="")
    status = Column(String(30), default="new")


class EmailMessage(Base):
    __tablename__ = "email_messages"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id"), nullable=False)
    direction = Column(String(20), default="outbound")
    stage = Column(String(30), default="initial")
    subject = Column(String(300), default="")
    body = Column(Text, default="")
    fact_sources_json = Column(Text, default="[]")
    reply_label = Column(String(30), default="")
    approved = Column(Boolean, default=False)
    sent_at = Column(DateTime, nullable=True)
    dedupe_key = Column(String(255), unique=True, nullable=True)


class AIUsageLog(Base):
    __tablename__ = "ai_usage_logs"
    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, nullable=False, index=True)
    lead_id = Column(Integer, nullable=True)
    model_name = Column(String(100), default="")
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    estimated_cost_usd = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)


def init_db():
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
