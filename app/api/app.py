"""The API behind the officer review page."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.absence.disclosures import load_disclosures
from app.absence.engine import AbsenceEngine
from app.api.models import (
    MAX_BODY_BYTES,
    AnalyzeRequest,
    DecisionRequest,
    UploadRequest,
    explain,
)
from app.api.precedents import build_precedents, failed_precedents
from app.api.review import COMPLETE, analysis_state, approval, build_list_item, build_review
from app.api.store import Analysis, Record, ReviewStore
from app.api.text_checks import reason_to_refuse
from app.inspection.agent import InspectionAgent, log_internal_error, problem_code
from app.inspection.cache import InspectionCache
from app.inspection.result import RATE_LIMITED
from app.inspection.rules import AllRules, load_rules
from app.llm.client import Backend, MaskedLLMClient
from app.masking.masker import restore_text
from app.masking.store import MappingStore
from app.precedent.lookup import Document, PrecedentLookup

VAR = Path(__file__).resolve().parents[2] / "var"
WEB = Path(__file__).resolve().parents[1] / "web"

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    # The browser may load only our own scripts and styles, and talk only to this app.
    # form-action: a form can never send itself, which would put names in the address.
    # require-trusted-types-for: browsers that know it refuse innerHTML altogether.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        "require-trusted-types-for 'script'; trusted-types 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_app(backend: Backend, folder: Path = VAR) -> FastAPI:
    """Tests pass a fake backend and a temporary folder."""
    rules = load_rules()
    masking = MappingStore(folder / "masking.db")
    reviews = ReviewStore(folder / "review.db")
    client = MaskedLLMClient(backend, masking)
    cache = InspectionCache(folder / "inspection_cache.db")
    agent = InspectionAgent(client, masking, AllRules(rules), cache)
    disclosures = load_disclosures()
    absence = AbsenceEngine(client, masking, disclosures, cache)
    # The agent and the engine above are not given this, so past decisions cannot reach them.
    averages = InspectionCache(folder / "precedent_cache.db")
    lookup = PrecedentLookup(client, masking, disclosures, cache, averages)

    # The built-in docs page loads scripts from outside, next to client data. So it is off.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # Another website cannot reach this app by pointing its own domain at 127.0.0.1.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Checked before the body is read. A chunked body does not say its size.
        if "transfer-encoding" in request.headers:
            response = JSONResponse({"detail": "Send the request with its length."}, 411)
        elif int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            response = JSONResponse({"detail": "The request is too large."}, 413)
        else:
            try:
                response = await call_next(request)
            except Exception as error:
                # If this went further, the server would log its message, which can hold PII.
                log_internal_error(error)
                response = JSONResponse(
                    {"detail": "Something went wrong in this app. Contact support."}, 500
                )
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            {"detail": "The request is not valid.", "problems": explain(error.errors())}, 422
        )

    def find(document_id: str) -> Record:
        record = reviews.get(document_id)
        if record is None:
            raise HTTPException(404, "There is no document with this id.")
        return record

    def review(document_id: str) -> dict[str, Any]:
        return build_review(find(document_id), masking.load(document_id))

    # Plain "def": FastAPI runs these in threads, so a slow AI call does not block others.

    @app.post("/api/documents", status_code=201)
    def upload(body: UploadRequest) -> dict[str, Any]:
        if reason := reason_to_refuse(body.filename, body.text):
            raise HTTPException(422, reason)
        # Random, because a file name can contain a client's name.
        document_id = str(uuid4())
        client.mask_document(document_id, body.text, body.known_names)
        reviews.add(document_id, body.filename, body.document_type)
        return build_list_item(find(document_id))

    @app.get("/api/documents")
    def list_documents() -> list[dict[str, Any]]:
        return [build_list_item(record) for record in reviews.all()]

    @app.get("/api/documents/{document_id}")
    def get_document(document_id: str) -> dict[str, Any]:
        return review(document_id)

    @app.post("/api/documents/{document_id}/analyze")
    def analyze(document_id: str, body: AnalyzeRequest | None = None) -> dict[str, Any]:
        too_late = HTTPException(409, "This document already has a decision, which is final.")
        record = find(document_id)
        if record.decision:
            raise too_late
        saved = masking.load(document_id)
        original = restore_text(saved.masked_text, saved.spans)
        fresh = body.fresh if body else False
        result = agent.inspect(document_id, original, fresh=fresh)
        limited = any(section.problem == RATE_LIMITED for section in result.sections)
        checked = absence.check(document_id, record.document_type, fresh, limited)
        flagged = {flag.rule_id for flag in result.flags}
        analysis = Analysis(
            result=result,
            rules=[r for r in rules if r.rule_id in flagged],
            disclosures=checked,
        )
        # An officer may have decided while the AI was working.
        if not reviews.save_analysis(document_id, analysis):
            raise too_late
        return review(document_id)

    @app.get("/api/documents/{document_id}/precedents")
    def precedents(document_id: str) -> dict[str, Any]:
        """Similar past decisions, only for the officer to read. This saves no review data."""
        record = find(document_id)
        try:
            decided = [r for r in reviews.all() if r.decision]
            decided.sort(key=lambda r: r.decided_at, reverse=True)  # newest decision first
            found = lookup.find(
                Document(record.document_id, record.document_type),
                [Document(r.document_id, r.document_type) for r in decided],
            )
            return build_precedents(found, decided, masking.load)
        except Exception as error:
            problem_code(error)  # logs a bug in our own code, without any text
            return failed_precedents()

    @app.post("/api/documents/{document_id}/decision")
    def decide(document_id: str, body: DecisionRequest) -> dict[str, Any]:
        """The only place a document's status can change. A human calls this."""
        record = find(document_id)
        allowed = approval(record)
        refused = record.decision is not None or record.analysis is None
        if not refused and body.analysed_at != record.analysed_at:
            raise HTTPException(
                409, "The analysis has changed since you opened it. Read the new one first."
            )
        if body.decision == "approved":
            unconfirmed = allowed["needs_confirmation"] and not body.confirm_incomplete
            refused = not allowed["possible"] or unconfirmed
        if refused:
            raise HTTPException(409, allowed["message"])
        complete = analysis_state(record.analysis) == COMPLETE
        if not reviews.save_decision(record, body.decision, body.officer, body.note, complete):
            raise HTTPException(409, "This document has just changed. Load it again.")
        return review(document_id)

    # Last, so it only gets the addresses that are not part of the API.
    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
