from contextlib import asynccontextmanager
from datetime import datetime, timezone
import os
import secrets
from typing import List, Optional
from uuid import UUID, uuid4

from shared.env_loader import load_environment

load_environment()

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks, Request, Form, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from sqlmodel import Session, create_engine, select, SQLModel

from cloud_hub.models import Tenant, Channel, VideoJob, VideoJobAttempt, WorkerNode, AffiliateProduct, PerformanceLog
from cloud_hub.core.intelligence import run_scout_phase, run_viral_score_phase
from cloud_hub.core.copywriter import run_copywriter_phase
from cloud_hub.core.job_lifecycle import (
    JobLifecycleError,
    JobState,
    approve_job_for_publish,
    authenticate_worker,
    cancel_job_atomic,
    claim_next_job_atomic,
    recover_abandoned_jobs,
    renew_attempt_heartbeat,
    resolve_upload_unknown_with_watchdog_and_reconciliation,
    transition_job_state_fenced,
)

# =============================================================================
# 1. HASHING DE SENHAS (ARGON2ID) E BOOTSTRAP ADMINISTRATIVO CONTROLADO
# =============================================================================
_password_hasher = PasswordHasher()
_ALLOWED_BOOTSTRAP_PLANS = {"free", "starter", "pro", "enterprise"}


def hash_password(password: str) -> str:
    """Gera hash Argon2id seguro para armazenamento de senha."""
    if not password or not isinstance(password, str):
        raise ValueError("Senha inválida para geração de hash.")
    return _password_hasher.hash(password)


def verify_password(stored_hash: Optional[str], password: str) -> bool:
    """Verifica senha contra hash Argon2id; rejeita hash ausente ou inválido."""
    if not stored_hash or not password:
        return False
    try:
        return _password_hasher.verify(stored_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def _run_admin_bootstrap(session: Session) -> bool:
    """
    Executa bootstrap administrativo somente quando ENABLE_ADMIN_BOOTSTRAP=1/true
    e com configuração explícita e validada via variáveis de ambiente.
    """
    enabled = (os.getenv("ENABLE_ADMIN_BOOTSTRAP") or "").strip().lower()
    if enabled not in {"1", "true"}:
        return False

    admin_email = (os.getenv("BOOTSTRAP_ADMIN_EMAIL") or "").strip()
    if not admin_email or "@" not in admin_email:
        raise RuntimeError(
            "BOOTSTRAP_ADMIN_EMAIL obrigatório e válido quando ENABLE_ADMIN_BOOTSTRAP está ativo."
        )

    admin_password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD") or ""
    if not admin_password.strip():
        raise RuntimeError(
            "BOOTSTRAP_ADMIN_PASSWORD obrigatória quando ENABLE_ADMIN_BOOTSTRAP está ativo."
        )

    admin_name = (os.getenv("BOOTSTRAP_ADMIN_NAME") or "Super Admin").strip() or "Super Admin"
    plan_type = (os.getenv("BOOTSTRAP_ADMIN_PLAN") or "free").strip().lower()
    if plan_type not in _ALLOWED_BOOTSTRAP_PLANS:
        raise ValueError(
            f"BOOTSTRAP_ADMIN_PLAN inválido: '{plan_type}'. Permitidos: {sorted(_ALLOWED_BOOTSTRAP_PLANS)}"
        )

    raw_credits = (os.getenv("BOOTSTRAP_ADMIN_CREDITS") or "0").strip()
    try:
        credits_balance = int(raw_credits)
    except ValueError as exc:
        raise ValueError(f"BOOTSTRAP_ADMIN_CREDITS inválido: '{raw_credits}'") from exc
    if credits_balance < 0:
        raise ValueError("BOOTSTRAP_ADMIN_CREDITS não pode ser negativo.")

    admin = session.exec(select(Tenant).where(Tenant.email == admin_email)).first()
    if not admin:
        admin = Tenant(
            name=admin_name,
            email=admin_email,
            plan_type=plan_type,
            credits_balance=credits_balance,
            auto_approve_content=False,
            password_hash=hash_password(admin_password),
        )
        session.add(admin)
        session.commit()
        session.refresh(admin)
    elif not admin.password_hash:
        raise RuntimeError(
            "Administrador preexistente sem password_hash; não será sobrescrito silenciosamente."
        )

    create_master = (os.getenv("BOOTSTRAP_CREATE_MASTER_CHANNEL") or "").strip().lower()
    if create_master in {"1", "true"}:
        master_channel = session.exec(
            select(Channel).where(
                Channel.tenant_id == admin.id,
                Channel.language == "en-US",
            )
        ).first()
        if not master_channel:
            new_channel = Channel(
                tenant_id=admin.id,
                name="Master AI Stories US",
                niche="AI + Money + Stories",
                language="en-US",
                market_region="North America",
                active=True,
            )
            session.add(new_channel)
            session.commit()

    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    if engine:
        with Session(engine) as session:
            _run_admin_bootstrap(session)
    yield

# =============================================================================
# 2. INICIALIZAÇÃO DA APLICAÇÃO (Ligando o lifespan)
# =============================================================================
app = FastAPI(
    title="Dark Channel Factory Cloud-Hub API", 
    version="2.1",
    lifespan=lifespan # <--- IMPORTANTE: Ativa a automação de arranque
)

# =============================================================================
# 1. CONFIGURAÇÕES INICIAIS E BANCO DE DADOS
# =============================================================================
DATABASE_URL = os.getenv("DATABASE_URL")
if (
    DATABASE_URL
    and DATABASE_URL.startswith(("postgres://", "postgresql://"))
    and "sslmode=" not in DATABASE_URL
):
    separator = "&" if "?" in DATABASE_URL else "?"
    DATABASE_URL += f"{separator}sslmode=require"

def create_resilient_engine():
    is_homolog = os.getenv("FACTORY_ENV", "").strip().lower() in {"homologation", "homolog"}
    if DATABASE_URL:
        try:
            eng = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=300)
            with eng.connect() as conn:
                pass
            from migrate_db import migrate
            migrate(eng)
            return eng
        except Exception as exc:
            if is_homolog:
                raise
            print(f"⚠️ [CloudHub] Banco de dados remoto indisponível ({exc}). Ativando fallback para SQLite local...")

    if is_homolog:
        raise RuntimeError("DATABASE_URL obrigatória e válida em modo homologation (fallback silencioso proibido).")

    if os.getenv("VERCEL"):
        sqlite_path = "/tmp/factory.db"
    else:
        sqlite_path = os.path.abspath(os.getenv("SQLITE_PATH", "output/logs/factory.db"))
    os.makedirs(os.path.dirname(sqlite_path), exist_ok=True)
    eng = create_engine(f"sqlite:///{sqlite_path}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    from migrate_db import migrate
    migrate(eng)
    return eng

engine = create_resilient_engine()

def get_session():
    if not engine:
        raise HTTPException(status_code=500, detail="Database not configured")
    with Session(engine) as session:
        yield session

# =============================================================================
# 2. INICIALIZAÇÃO DA APLICAÇÃO (O "app" nasce aqui)
# =============================================================================
# A segunda instância abaixo foi REMOVIDA - estava sobrescrevendo o app com lifespan

# =============================================================================
# 3. SEGURANÇA E AUTH (SESSÃO VIA COOKIE)
# =============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates_path = os.path.join(BASE_DIR, "templates")
templates = Jinja2Templates(directory=templates_path)

def get_current_tenant(request: Request, session: Session = Depends(get_session)) -> Tenant:
    tenant_id = request.cookies.get("session_tenant_id") or request.headers.get("X-Tenant-ID")
    if not tenant_id:
        raise HTTPException(status_code=401, detail="Não autenticado")
    
    try:
        tenant_uuid = UUID(str(tenant_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=401, detail="Identificador de sessão inválido")

    tenant = session.get(Tenant, tenant_uuid)
    if not tenant:
        raise HTTPException(status_code=401, detail="Sessão inválida")
    return tenant

# Super Admin fallback (Basic Auth)
security = HTTPBasic()
def authenticate_admin(credentials: HTTPBasicCredentials = Depends(security)):
    correct_user = os.getenv("ADMIN_USER")
    correct_pass = os.getenv("ADMIN_PASS")
    if not correct_user or not correct_pass:
        raise HTTPException(
            status_code=503,
            detail="Autenticação administrativa não configurada no ambiente",
        )
    if not (secrets.compare_digest(credentials.username, correct_user) and
            secrets.compare_digest(credentials.password, correct_pass)):
        raise HTTPException(status_code=401, detail="Credenciais Inválidas", headers={"WWW-Authenticate": "Basic"})
    return credentials.username


# =============================================================================
# 4. ROTAS PRINCIPAIS
# =============================================================================

@app.get("/", response_class=HTMLResponse, tags=["Dashboard"])
def read_dashboard(request: Request, session: Session = Depends(get_session)):
    tenant_id = request.cookies.get("session_tenant_id")
    if not tenant_id:
        return RedirectResponse(url="/login")
    
    tenant = session.get(Tenant, UUID(tenant_id))
    # Filtra jobs apenas deste Tenant
    jobs = session.exec(
        select(VideoJob)
        .join(Channel)
        .where(Channel.tenant_id == tenant.id)
        .order_by(VideoJob.created_at.desc())
    ).all()
    
    channels = session.exec(select(Channel).where(Channel.tenant_id == tenant.id)).all()
    
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "request": request,
            "jobs": jobs,
            "channels": channels,
            "stats": {
                "total": len(jobs),
                "published": len([j for j in jobs if j.status == "PUBLISHED"]),
                "user": tenant.name
            }
        }
    )

# --- LOGIN / LOGOUT ---
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@app.post("/login")
def login_action(response: Response, username: str = Form(...), password: str = Form(...), session: Session = Depends(get_session)):
    # Busca Tenant por email
    tenant = session.exec(select(Tenant).where(Tenant.email == username)).first()
    
    # Fail-closed: exige hash Argon2id válido (sem senha padrão ou texto puro)
    if tenant and verify_password(tenant.password_hash, password):
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie(key="session_tenant_id", value=str(tenant.id))
        return resp
            
    return RedirectResponse(url="/login?error=1", status_code=303)

@app.get("/logout")
def logout():
    resp = RedirectResponse(url="/login")
    resp.delete_cookie("session_tenant_id")
    return resp

# --- CONFIGURAÇÕES (API KEYS) ---
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, tenant: Tenant = Depends(get_current_tenant)):
    return templates.TemplateResponse("settings.html", {"request": request, "tenant": tenant})

@app.post("/settings")
def save_settings(
    gemini: str = Form(""), openai: str = Form(""), pexels: str = Form(""), 
    pixabay: str = Form(""), deepseek: str = Form(""), anthropic: str = Form(""),
    tenant: Tenant = Depends(get_current_tenant), session: Session = Depends(get_session)
):
    tenant.personal_api_keys = {
        "gemini": gemini, "openai": openai, "pexels": pexels,
        "pixabay": pixabay, "deepseek": deepseek, "anthropic": anthropic
    }
    session.add(tenant)
    session.commit()
    return RedirectResponse(url="/settings?success=1", status_code=303)

# --- CANAIS E NICHOS ---
@app.get("/channels", response_class=HTMLResponse)
def channels_page(request: Request, tenant: Tenant = Depends(get_current_tenant), session: Session = Depends(get_session)):
    channels = session.exec(select(Channel).where(Channel.tenant_id == tenant.id)).all()
    return templates.TemplateResponse("channels.html", {"request": request, "tenant": tenant, "channels": channels})

@app.post("/channels")
def add_channel(
    name: str = Form(...), niche: str = Form(...), youtube_channel_id: str = Form(""), 
    language: str = Form("pt-BR"), tenant: Tenant = Depends(get_current_tenant), 
    session: Session = Depends(get_session)
):
    new_channel = Channel(
        tenant_id=tenant.id,
        name=name,
        niche=niche,
        youtube_channel_id=youtube_channel_id,
        language=language,
        market_region="Default",
        active=True
    )
    session.add(new_channel)
    session.commit()
    return RedirectResponse(url="/channels", status_code=303)

# --- GLOBAL VIRAL SCOUT (Sprint 1, modo sombra: só leitura/ranking) ---
@app.get("/global-viral-scout", response_class=HTMLResponse, tags=["Intelligence"])
def global_viral_scout_panel(request: Request, admin: str = Depends(authenticate_admin)):
    """Painel mínimo somente leitura (admin). Não produz nem publica.

    É inteligência do operador (ranking/quota/erros), não dado de tenant:
    por isso Basic Auth admin, e não a sessão de tenant."""
    from cloud_hub.global_viral_scout import MonitoringProfile, ScoutStore
    store = ScoutStore(engine)
    profile = store.get_profile("us_aibusinessus") or MonitoringProfile()
    panel = store.panel_data(profile.profile_key, datetime.now(timezone.utc))
    return templates.TemplateResponse(
        request=request, name="global_viral_scout.html",
        context={"request": request, "panel": panel})

@app.post("/admin/trigger-global-viral-scout", tags=["Intelligence"])
def trigger_global_viral_scout(request: Request, dry_run: bool = False,
                               admin: str = Depends(authenticate_admin)):
    """Disparo manual protegido (Basic Auth admin existente).

    Modo sombra: coleta/ranking apenas; nunca cria VideoJob nem publica.
    Exige header X-GVS-Trigger: 1 (anti-CSRF: form cross-site com Basic
    Auth do navegador não consegue setar header customizado).
    """
    if request.headers.get("x-gvs-trigger") != "1":
        raise HTTPException(status_code=403,
                            detail="Header X-GVS-Trigger: 1 obrigatório")
    from cloud_hub.global_viral_scout import (
        GlobalViralScout, MonitoringProfile, ScoutStore, fixture_transport)
    store = ScoutStore(engine)
    now = datetime.now(timezone.utc)
    store.seed_default_profiles(now)
    profile = store.get_profile("us_aibusinessus") or MonitoringProfile()
    if dry_run:
        scout = GlobalViralScout(store, api_key=None, transport=fixture_transport(now))
        return scout.run(profile, now=now, mode="dry_run")
    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=503,
                            detail="YOUTUBE_API_KEY ausente (leitura pública não exige OAuth)")
    return GlobalViralScout(store, api_key=api_key).run(profile, now=now, mode="live")

@app.get("/viral-content-intelligence", response_class=HTMLResponse, tags=["Intelligence"])
def viral_content_intelligence_panel(request: Request, admin: str = Depends(authenticate_admin)):
    """Painel Sprint 2 somente leitura (admin): análises de título/thumbnail
    e status de aprovação. Não produz, não publica, não aprova sozinho."""
    from cloud_hub.global_viral_scout import ScoutStore
    from cloud_hub.viral_content_intelligence import ViralContentIntelligence
    service = ViralContentIntelligence(ScoutStore(engine))
    panel = service.panel_data("us_aibusinessus")
    return templates.TemplateResponse(
        request=request, name="viral_content_intelligence.html",
        context={"request": request, "panel": panel})

@app.get("/audience-comment-intelligence", response_class=HTMLResponse, tags=["Intelligence"])
def audience_comment_intelligence_panel(request: Request, admin: str = Depends(authenticate_admin)):
    """Painel Sprint 3 somente leitura (admin): demandas da audiência
    mineradas dos comentários. Não produz, não publica, não expõe autor."""
    from cloud_hub.global_viral_scout import ScoutStore
    from cloud_hub.audience_comment_intelligence import AudienceCommentIntelligence
    service = AudienceCommentIntelligence(ScoutStore(engine))
    panel = service.panel_data("us_aibusinessus")
    return templates.TemplateResponse(
        request=request, name="audience_comment_intelligence.html",
        context={"request": request, "panel": panel})

@app.get("/opportunity-engine", response_class=HTMLResponse, tags=["Intelligence"])
def opportunity_engine_panel(request: Request, admin: str = Depends(authenticate_admin)):
    """Painel Sprint 4 (admin): oportunidades A/B/híbridas, brief e plano
    visual. Leitura + decisão de Derik; aprovar não produz nem publica."""
    from cloud_hub.global_viral_scout import ScoutStore
    from cloud_hub.opportunity_engine import OpportunityEngine
    service = OpportunityEngine(ScoutStore(engine))
    panel = service.panel_data("us_aibusinessus")
    return templates.TemplateResponse(
        request=request, name="opportunity_engine.html",
        context={"request": request, "panel": panel})

@app.post("/admin/opportunity-engine/{opportunity_id}/decision", tags=["Intelligence"])
def opportunity_engine_decision(opportunity_id: str, request: Request,
                                status: str = Form(...),
                                note: str = Form(""),
                                title: str = Form(""),
                                change_title: bool = Form(False),
                                allow_partial: bool = Form(False),
                                change_decision: bool = Form(False),
                                admin: str = Depends(authenticate_admin)):
    """Decisão protegida (Basic Auth admin, sem sessão de tenant).

    Exige header X-OPP-Decision: 1 (anti-CSRF). Aprovar NÃO produz,
    NÃO publica e NÃO cria VideoJob (modo sombra)."""
    if request.headers.get("x-opp-decision") != "1":
        raise HTTPException(status_code=403,
                            detail="Header X-OPP-Decision: 1 obrigatório")
    from cloud_hub.global_viral_scout import ScoutStore
    from cloud_hub.opportunity_engine import (
        OpportunityBlocked, OpportunityEngine)
    service = OpportunityEngine(ScoutStore(engine))
    try:
        # Chamada direta (testes) recebe os defaults Form(...) crus;
        # só str/bool reais entram na decisão.
        return service.decide(
            opportunity_id, status,
            note if isinstance(note, str) and note else None,
            title=title if isinstance(title, str) and title else None,
            change_title=change_title is True,
            allow_partial=allow_partial is True,
            change_decision=change_decision is True)
    except OpportunityBlocked as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@app.get("/api/health", tags=["System"])
def health_check():
    return {"status": "healthy", "server": "vercel", "db": "connected" if engine else "error"}


# =============================================================================
# 5. GESTÃO DE TENANTS & ADMIN
# =============================================================================

@app.post("/admin/init-super-admin", tags=["Admin"])
def init_super_admin(
    _admin_user: str = Depends(authenticate_admin),
    session: Session = Depends(get_session),
):
    """Executa bootstrap administrativo controlado (sem e-mail fixo hardcoded)."""
    created = _run_admin_bootstrap(session)
    return {"status": "ok", "bootstrapped": created}


@app.get("/admin/all-jobs", tags=["Admin"])
def get_all_jobs(
    _admin_user: str = Depends(authenticate_admin),
    session: Session = Depends(get_session),
):
    """Acesso administrativo autenticado aos jobs."""
    jobs = session.exec(select(VideoJob)).all()
    return jobs


# =============================================================================
# 6. SMART MONETIZATION & ANALYST WEBHOOKS
# =============================================================================

@app.post("/webhooks/hotmart", tags=["Finance"])
async def hotmart_webhook(request: Request, background_tasks: BackgroundTasks, session: Session = Depends(get_session)):
    data = await request.json()
    src = data.get("src") or data.get("hsrc")
    
    if src and "-" in src:
        try:
            # Tracking code format: channel_id[:8]-video_uuid, so split on first '-' only
            parts = src.split("-", 1)
            if len(parts) == 2:
                video_id_str = parts[1]
                video_uuid = UUID(video_id_str)
                commission_value = float(data.get("commission", {}).get("value", 0))
                background_tasks.add_task(update_roi, video_uuid, commission_value, session)
                return {"status": "assigned", "video_id": video_id_str}
        except:
            pass

    return {"status": "received", "msg": "No tracking ID found"}


@app.post("/webhooks/clickbank", tags=["Finance"])
async def clickbank_webhook(request: Request, background_tasks: BackgroundTasks, session: Session = Depends(get_session)):
    data = await request.json()
    tid = data.get("trackingId")
    
    if tid and "-" in tid:
        try:
            # Tracking code format: channel_id[:8]-video_uuid, so split on first '-' only
            parts = tid.split("-", 1)
            if len(parts) == 2:
                video_id_str = parts[1]
                video_uuid = UUID(video_id_str)
                revenue = float(data.get("payoutAmount", 0))
                background_tasks.add_task(update_roi, video_uuid, revenue, session)
                return {"status": "assigned", "video_id": video_id_str}
        except:
            pass
            
    return {"status": "received"}


def update_roi(video_uuid: UUID, value: float, session: Session):
    job = session.get(VideoJob, video_uuid)
    if not job:
        return

    log = session.exec(select(PerformanceLog).where(PerformanceLog.video_id == video_uuid)).first()
    if not log:
        # BUG FIX: VideoJob doesn't have tenant_id directly; must get it through channel
        channel = session.get(Channel, job.channel_id)
        tenant_id = channel.tenant_id if channel else None
        log = PerformanceLog(video_id=video_uuid, tenant_id=tenant_id)
        session.add(log)
    
    log.sales_count += 1
    log.affiliate_revenue += value
    log.last_updated = datetime.now(timezone.utc)
    
    session.commit()


# =============================================================================
# 7. PIPELINE DE INTELIGÊNCIA E OTIMIZAÇÃO (CLOUD)
# =============================================================================

@app.post("/admin/trigger-scout/{channel_id}", tags=["Intelligence"])
async def trigger_scout(
    channel_id: UUID, 
    production_profile: Optional[str] = None, 
    session: Session = Depends(get_session)
):
    channel = session.get(Channel, channel_id)
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found")
        
    job = await run_scout_phase(session, channel, production_profile=production_profile)
    score = await run_viral_score_phase(session, job)
    
    if score < 70:
        return {"status": "aborted", "reason": "Low viral score", "score": score}
        
    await run_copywriter_phase(session, job)
    
    return {
        "status": "success", 
        "job_id": job.id, 
        "topic": job.topic, 
        "affiliate": job.injected_affiliate_url,
        "production_profile": job.production_profile
    }

from pydantic import BaseModel, Field

class JobCreateRequest(BaseModel):
    channel_id: UUID
    topic: str
    production_profile: Optional[str] = None
    video_type: str = "LONG"
    video_director_mode: Optional[str] = None

@app.post("/jobs/create", tags=["Jobs"])
def create_video_job(
    payload: JobCreateRequest,
    tenant: Tenant = Depends(get_current_tenant),
    session: Session = Depends(get_session)
):
    # 1. Validação de campos obrigatórios e sanitização
    clean_topic = payload.topic.strip()
    if not clean_topic:
        raise HTTPException(status_code=400, detail="O campo 'topic' não pode ser vazio")

    clean_video_type = payload.video_type.strip().upper()
    if clean_video_type not in ["LONG", "SHORT"]:
        raise HTTPException(status_code=400, detail="O campo 'video_type' deve ser 'LONG' ou 'SHORT'")

    # 2. Validação estrita de production_profile
    validated_profile = None
    if payload.production_profile is not None:
        raw_prof = str(payload.production_profile).strip().upper()
        if raw_prof:
            from shared.production_profiles import PROFILES, _PROFILE_ALIASES
            resolved_key = _PROFILE_ALIASES.get(raw_prof, raw_prof)
            if resolved_key not in PROFILES:
                valid_profiles = list(PROFILES.keys())
                raise HTTPException(
                    status_code=400,
                    detail=f"Perfil de produção inválido: '{payload.production_profile}'. Valores permitidos: {valid_profiles}"
                )
            validated_profile = resolved_key

    # 2.5 Validação estrita de video_director_mode
    validated_director_mode = None
    if payload.video_director_mode is not None:
        from cloud_hub.core.video_director_integration import (
            InvalidVideoDirectorModeError,
            _normalize_mode_value,
        )
        try:
            validated_director_mode = _normalize_mode_value(payload.video_director_mode, "request")
        except InvalidVideoDirectorModeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # 3. Autorização e Isolamento Multitenant (Proteção contra criação em nome de terceiros)
    channel = session.get(Channel, payload.channel_id)
    if not channel:
        raise HTTPException(status_code=404, detail="Canal não encontrado")

    if channel.tenant_id != tenant.id:
        raise HTTPException(
            status_code=403,
            detail="Não autorizado: o canal especificado não pertence à sua organização"
        )

    # 4. Criação e persistência do job
    job = VideoJob(
        channel_id=channel.id,
        topic=clean_topic,
        video_type=clean_video_type,
        production_profile=validated_profile,
        video_director_mode=validated_director_mode,
        status="APPROVED",
        target_language=channel.language,
        is_master=True
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return {
        "status": "success",
        "job_id": job.id,
        "topic": job.topic,
        "production_profile": job.production_profile,
        "video_type": job.video_type,
        "channel_id": job.channel_id,
        "tenant_id": tenant.id
    }

@app.post("/admin/diagnose-and-model/{job_id}", tags=["Optimization"])
def diagnose_video_performance(job_id: UUID, session: Session = Depends(get_session)):
    job = session.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    metrics = job.performance_metrics or {}
    
    HOOK_THRESHOLD = 60.0
    CTR_THRESHOLD = 6.0
    needs_rework = []
    
    if metrics.get("hook_retention", 0.0) < HOOK_THRESHOLD:
        competitor_analysis = run_scout_phase(topic=job.topic, focus="hook_structure")
        job.optimization_notes = f"Hook fraco. Modelar: {competitor_analysis['top_hook_pattern']}"
        needs_rework.append("HOOK")
        
    if metrics.get("ctr", 0.0) < CTR_THRESHOLD:
        thumb_analysis = run_scout_phase(topic=job.topic, focus="thumbnail_visuals")
        if job.optimization_notes:
            job.optimization_notes += f" | CTR baixo. Usar: {thumb_analysis['winning_color_scheme']}"
        else:
            job.optimization_notes = f"CTR baixo. Usar: {thumb_analysis['winning_color_scheme']}"
        needs_rework.append("THUMBNAIL")
        
    session.add(job)
    session.commit()
    
    return {"needs_rework": needs_rework, "advice": job.optimization_notes}

@app.post("/admin/auto-scale-top20", tags=["Scaling Engine"])
def auto_scale_top_20_percent(tenant_id: UUID, session: Session = Depends(get_session)):
    master_jobs = session.exec(
        select(VideoJob).where(
            VideoJob.is_master == True,
            VideoJob.status == "PUBLISHED",
            VideoJob.is_cloned == False
        )
    ).all()
    
    if not master_jobs:
        return {"message": "Nenhum vídeo novo para analisar."}

    def calculate_power(job: VideoJob):
        metrics = job.performance_metrics or {}
        ctr = metrics.get("ctr", 0.0)
        retention = metrics.get("retention", 0.0)
        return ctr * retention

    ranked_jobs = sorted(master_jobs, key=calculate_power, reverse=True)
    top_20_count = max(1, int(len(ranked_jobs) * 0.20))
    elite_videos = ranked_jobs[:top_20_count]
    
    clones_channels = session.exec(
        select(Channel).where(
            Channel.tenant_id == tenant_id,
            Channel.niche == "AI + Money + Stories",
            Channel.language.in_(["es-ES", "de-DE", "fr-FR", "ar-SA"])
        )
    ).all()

    clones_created = 0
    for master in elite_videos:
        for clone_channel in clones_channels:
            new_job = VideoJob(
                channel_id=clone_channel.id,
                status="PENDING_TRANSLATION",
                topic=master.topic,
                is_master=False,
                parent_job_id=master.id,
                target_language=clone_channel.language,
                script_data=master.script_data,
                production_profile=master.production_profile
            )
            session.add(new_job)
            clones_created += 1
            
        master.is_cloned = True
        session.add(master)

    session.commit()
    
    return {
        "status": "success",
        "analyzed_videos": len(ranked_jobs),
        "elite_videos_selected": len(elite_videos),
        "clones_dispatched": clones_created,
        "message": "Filtro Top 20% aplicado com sucesso. Fábrica de clones ativada!"
    }

@app.post("/admin/validate-and-clone/{job_id}", tags=["Scaling Engine"])
def validate_and_clone_video(job_id: UUID, session: Session = Depends(get_session)):
    master_job = session.get(VideoJob, job_id)
    if not master_job or not master_job.is_master:
        raise HTTPException(status_code=400, detail="Job não encontrado ou não é um Master (Inglês)")
        
    metrics = master_job.performance_metrics
    ctr = metrics.get("ctr", 0.0)
    retention = metrics.get("retention", 0.0)
    
    if ctr < 6.0 or retention < 40.0:
        return {"status": "rejected", "message": f"Vídeo flopou (CTR: {ctr}%, Ret: {retention}%). Não será replicado."}
        
    clones_channels = session.exec(
        select(Channel).where(
            Channel.tenant_id == master_job.channel_id,
            Channel.niche == "AI + Money + Stories",
            Channel.language.in_(["es-ES", "de-DE", "fr-FR", "ar-SA"])
        )
    ).all()
    
    cloned_jobs = []
    for clone_channel in clones_channels:
        new_job = VideoJob(
            channel_id=clone_channel.id,
            status="PENDING_TRANSLATION",
            topic=master_job.topic,
            is_master=False,
            parent_job_id=master_job.id,
            target_language=clone_channel.language,
            script_data=master_job.script_data,
            production_profile=master_job.production_profile
        )
        session.add(new_job)
        cloned_jobs.append(new_job)
        
    session.commit()
    
    return {
        "status": "success", 
        "message": "Vídeo validado! Clones gerados para a rede.",
        "clones_created": len(cloned_jobs)
    }


# =============================================================================
# 8. INTERFACE COM O WORKER LOCAL, LIFECYCLE, ATOMIC CLAIM, LEASE & FENCING
# =============================================================================

def _extract_worker_token(request: Request) -> Optional[str]:
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return (request.headers.get("X-Worker-Token") or "").strip() or None


def get_current_worker(request: Request, session: Session = Depends(get_session)) -> WorkerNode:
    """
    Autentica o worker a partir dos headers X-Worker-ID e Authorization: Bearer <token> (ou X-Worker-Token).
    A autorização de tenant e canal deriva exclusivamente da identidade autenticada no servidor.
    """
    worker_id = (request.headers.get("X-Worker-ID") or "").strip() or None
    raw_token = _extract_worker_token(request)
    try:
        return authenticate_worker(session, worker_id=worker_id, raw_token=raw_token)
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


class WorkerHeartbeatRequest(BaseModel):
    job_id: UUID
    attempt_id: UUID
    fencing_token: int
    tenant_id: Optional[UUID] = None
    channel_id: Optional[UUID] = None


class WorkerStatusUpdateRequest(BaseModel):
    job_id: Optional[UUID] = None
    attempt_id: UUID
    fencing_token: int
    status: str
    error: Optional[str] = None
    published_url: Optional[str] = None
    execution_id: Optional[str] = None
    tenant_id: Optional[UUID] = None
    channel_id: Optional[UUID] = None


class JobCancelRequest(BaseModel):
    reason: Optional[str] = "Cancelled by operator"


class UploadUnknownResolutionRequest(BaseModel):
    attempt_id: UUID
    fencing_token: int
    termination_verification: str
    reconciliation_status: str
    published_url: Optional[str] = None
    execution_id: Optional[str] = None


def _is_worker_multi_region_authorized(worker: WorkerNode) -> bool:
    """
    Verifica no servidor se um worker sem vínculo de canal único (channel_id is None)
    está explicitamente autorizado para escopo multi-região via MULTI_REGION_WORKER_IDS.
    """
    if worker.channel_id is not None:
        return False
    raw = (os.getenv("MULTI_REGION_WORKER_IDS") or "").strip()
    if not raw:
        return False
    allowed_ids = {item.strip() for item in raw.split(",") if item.strip()}
    return worker.worker_id in allowed_ids or "*" in allowed_ids


def _execute_worker_claim(
    *,
    worker: WorkerNode,
    session: Session,
    channel_id: Optional[UUID] = None,
    tenant_id: Optional[UUID] = None,
    market_region: Optional[str] = None,
    phase: str = "RENDER",
):
    try:
        claimed = claim_next_job_atomic(
            session,
            worker=worker,
            requested_channel_id=channel_id,
            requested_tenant_id=tenant_id,
            requested_market_region=market_region,
            allow_multi_region=_is_worker_multi_region_authorized(worker),
            claim_phase=phase,
        )
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    if not claimed:
        return {"status": "idle", "msg": "No jobs ready for processing"}
    return claimed.to_api_dict()


@app.post("/worker/next-job", tags=["Worker"])
@app.get("/worker/next-job", tags=["Worker"])
def get_next_job_root(
    channel_id: Optional[UUID] = None,
    tenant_id: Optional[UUID] = None,
    market_region: Optional[str] = None,
    phase: str = "RENDER",
    worker: WorkerNode = Depends(get_current_worker),
    session: Session = Depends(get_session),
):
    """
    Aquisição atômica de job com autenticação obrigatória de worker.
    Nunca confia em tenant_id/channel_id/market_region do cliente sem validar contra o WorkerNode autenticado.
    Nunca utiliza fallback de e-mail fixo.
    """
    return _execute_worker_claim(
        worker=worker,
        session=session,
        channel_id=channel_id,
        tenant_id=tenant_id,
        market_region=market_region,
        phase=phase,
    )


@app.post("/worker/next-job/{market_region}", tags=["Worker"])
@app.get("/worker/next-job/{market_region}", tags=["Worker"])
def get_next_job(
    market_region: str,
    channel_id: Optional[UUID] = None,
    tenant_id: Optional[UUID] = None,
    phase: str = "RENDER",
    worker: WorkerNode = Depends(get_current_worker),
    session: Session = Depends(get_session),
):
    """
    Endpoint compatível com rota regionalizada `/worker/next-job/{market_region}`,
    exigindo worker autenticado, normalização e validação de market_region no servidor,
    claim atômico e sem qualquer fallback global de tenant.
    """
    return _execute_worker_claim(
        worker=worker,
        session=session,
        channel_id=channel_id,
        tenant_id=tenant_id,
        market_region=market_region,
        phase=phase,
    )


@app.post("/worker/heartbeat/{job_id}", tags=["Worker"])
@app.post("/worker/heartbeat", tags=["Worker"])
def worker_heartbeat(
    payload: WorkerHeartbeatRequest,
    job_id: Optional[UUID] = None,
    worker: WorkerNode = Depends(get_current_worker),
    session: Session = Depends(get_session),
):
    target_job_id = job_id or payload.job_id
    if job_id is not None and payload.job_id != job_id:
        raise HTTPException(status_code=400, detail="Divergência de job_id entre rota e payload")
    if payload.tenant_id is not None and payload.tenant_id != worker.tenant_id:
        raise HTTPException(status_code=403, detail="Não autorizado: tenant_id divergente do worker autenticado")
    if payload.channel_id is not None and worker.channel_id is not None and payload.channel_id != worker.channel_id:
        raise HTTPException(status_code=403, detail="Não autorizado: channel_id fora do escopo do worker")

    try:
        return renew_attempt_heartbeat(
            session,
            worker=worker,
            job_id=target_job_id,
            attempt_id=payload.attempt_id,
            fencing_token=payload.fencing_token,
        )
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@app.post("/worker/report-status/{job_id}", tags=["Worker"])
def report_status(
    job_id: UUID,
    status: Optional[str] = None,
    attempt_id: Optional[UUID] = None,
    fencing_token: Optional[int] = None,
    error: Optional[str] = None,
    published_url: Optional[str] = None,
    tenant_id: Optional[UUID] = None,
    channel_id: Optional[UUID] = None,
    payload: Optional[WorkerStatusUpdateRequest] = None,
    worker: WorkerNode = Depends(get_current_worker),
    session: Session = Depends(get_session),
):
    eff_status = (payload.status if payload else status) or ""
    eff_attempt_id = (payload.attempt_id if payload else attempt_id)
    eff_fencing = (payload.fencing_token if payload else fencing_token)
    eff_error = (payload.error if (payload and payload.error is not None) else error)
    eff_pub_url = (payload.published_url if (payload and payload.published_url is not None) else published_url)
    eff_exec_id = payload.execution_id if payload else None
    eff_tenant_id = payload.tenant_id if (payload and payload.tenant_id is not None) else tenant_id
    eff_channel_id = payload.channel_id if (payload and payload.channel_id is not None) else channel_id

    if payload and payload.job_id is not None and payload.job_id != job_id:
        raise HTTPException(status_code=400, detail="Divergência de job_id entre rota e payload")
    if eff_tenant_id is not None and eff_tenant_id != worker.tenant_id:
        raise HTTPException(status_code=403, detail="Não autorizado: tenant_id divergente do worker autenticado")
    if eff_channel_id is not None and worker.channel_id is not None and eff_channel_id != worker.channel_id:
        raise HTTPException(status_code=403, detail="Não autorizado: channel_id fora do escopo do worker")
    if eff_attempt_id is None or eff_fencing is None:
        raise HTTPException(status_code=409, detail="attempt_id e fencing_token são obrigatórios para atualizar status")

    try:
        job_check = session.get(VideoJob, job_id)
        if job_check and eff_channel_id is not None and job_check.channel_id != eff_channel_id:
            raise HTTPException(status_code=403, detail="Não autorizado: channel_id não corresponde ao job")

        return transition_job_state_fenced(
            session,
            worker=worker,
            job_id=job_id,
            attempt_id=eff_attempt_id,
            fencing_token=eff_fencing,
            target_status=eff_status,
            error_message=eff_error,
            published_url=eff_pub_url,
            execution_id=eff_exec_id,
        )
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@app.post("/worker/job-status", tags=["Worker"])
def report_job_status_body(
    payload: WorkerStatusUpdateRequest,
    worker: WorkerNode = Depends(get_current_worker),
    session: Session = Depends(get_session),
):
    if payload.job_id is None:
        raise HTTPException(status_code=400, detail="job_id é obrigatório em /worker/job-status")
    return report_status(
        job_id=payload.job_id,
        payload=payload,
        worker=worker,
        session=session,
    )


@app.post("/jobs/{job_id}/approve-publish", tags=["Jobs"])
def approve_publish_endpoint(
    job_id: UUID,
    tenant: Tenant = Depends(get_current_tenant),
    session: Session = Depends(get_session),
):
    try:
        return approve_job_for_publish(session, job_id=job_id, tenant_id=tenant.id)
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@app.post("/jobs/{job_id}/cancel", tags=["Jobs"])
def cancel_job_endpoint(
    job_id: UUID,
    payload: Optional[JobCancelRequest] = None,
    tenant: Tenant = Depends(get_current_tenant),
    session: Session = Depends(get_session),
):
    try:
        return cancel_job_atomic(
            session,
            job_id=job_id,
            tenant_id=tenant.id,
            reason=(payload.reason if payload else "Cancelled by user"),
        )
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@app.post("/admin/recover-abandoned-jobs", tags=["Admin"])
def trigger_recover_abandoned_jobs(
    _admin_user: str = Depends(authenticate_admin),
    session: Session = Depends(get_session),
):
    return recover_abandoned_jobs(session)


@app.post("/jobs/{job_id}/resolve-upload-unknown", tags=["Jobs"])
def resolve_upload_unknown_endpoint(
    job_id: UUID,
    payload: UploadUnknownResolutionRequest,
    tenant: Tenant = Depends(get_current_tenant),
    session: Session = Depends(get_session),
):
    job = session.get(VideoJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    channel = session.get(Channel, job.channel_id)
    if not channel or channel.tenant_id != tenant.id:
        raise HTTPException(status_code=403, detail="Não autorizado: job pertence a outro tenant")
    try:
        return resolve_upload_unknown_with_watchdog_and_reconciliation(
            session,
            job_id=job_id,
            attempt_id=payload.attempt_id,
            fencing_token=payload.fencing_token,
            termination_verification=payload.termination_verification,
            reconciliation_status=payload.reconciliation_status,
            published_url=payload.published_url,
            execution_id=payload.execution_id,
        )
    except JobLifecycleError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@app.get("/api/cron/trigger-master", tags=["Cron"])
def cron_trigger_master(
    _admin_user: str = Depends(authenticate_admin),
    session: Session = Depends(get_session),
):
    master_channel = session.exec(
        select(Channel).where(
            Channel.niche == "AI + Money + Stories",
            Channel.language == "en-US",
            Channel.active == True
        )
    ).first()

    if not master_channel:
        return {"status": "error", "message": "Canal Master (Inglês) não encontrado."}

    new_job = VideoJob(
        channel_id=master_channel.id,
        status=JobState.QUEUED.value,
        is_master=True,
        target_language="en-US",
        topic="AI Money automation ideas"
    )
    
    session.add(new_job)
    session.commit()

    return {"status": "success", "message": "Fábrica acionada! Novo vídeo em inglês adicionado à fila."}