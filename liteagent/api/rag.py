"""Protected /api/v1/rag/{ingest,docs,search} endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status

from liteagent.schemas import DocumentResponse, RAGIngestPathRequest, RAGSearchRequest
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["rag"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.post("/rag/ingest", response_model=list[DocumentResponse])
async def ingest_rag(
    request: Request,
    file: Annotated[UploadFile | None, File()] = None,
    background: Annotated[bool, Query()] = False,
) -> list[DocumentResponse]:
    """Ingest uploaded file or JSON {path} via the concurrency=1 RAG worker."""
    rag_store = request.app.state.rag_store
    if file is not None:
        max_bytes = request.app.state.settings.max_request_bytes
        raw_bytes = await file.read(max_bytes + 1)
        if len(raw_bytes) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes).",
            )
        try:
            doc = await rag_store.ingest_bytes(
                file.filename or "uploaded.txt",
                raw_bytes,
                background=background,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return [DocumentResponse(**doc)]

    if "application/json" in request.headers.get("content-type", ""):
        parsed = RAGIngestPathRequest.model_validate(await request.json())
        try:
            docs = await rag_store.ingest_path(parsed.path, background=background)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return [DocumentResponse(**d) for d in docs]

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Provide either a multipart 'file' upload or JSON {'path': '...'}.",
    )


@router.get("/rag/docs", response_model=list[DocumentResponse])
async def list_rag_docs(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[DocumentResponse]:
    """List indexed RAG documents and status."""
    rows = await request.app.state.db.list_documents(limit=limit)
    return [DocumentResponse(**r) for r in rows]


@router.delete("/rag/docs/{doc_id}")
async def delete_rag_doc(doc_id: str, request: Request) -> dict[str, Any]:
    """Delete a document and cascade its chunks, FTS5 entries, and vectors."""
    deleted = await request.app.state.db.delete_document(doc_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{doc_id}' not found.",
        )
    return {"id": doc_id, "deleted": True}


@router.post("/rag/search")
async def search_rag(body: RAGSearchRequest, request: Request) -> list[dict[str, Any]]:
    """Run hybrid sqlite-vec cosine + FTS5 BM25 search with RRF (k=60)."""
    return await request.app.state.rag_store.search(query=body.query, top_k=body.top_k)


@router.get("/rag/contract")
async def rag_contract(request: Request) -> dict[str, Any]:
    """Advertise the shared embedding model/dimension/version contract.

    Devices must only share raw vectors when their contract matches; otherwise they
    sync document chunk text/metadata and regenerate local embeddings.
    """
    settings = request.app.state.settings
    stored = await request.app.state.db.get_embedding_contract()
    return {
        "model": settings.embedding_model,
        "dim": settings.embedding_dim,
        "version": settings.embedding_version,
        "stored": stored,
        "shared_vectors_allowed": stored is None
        or (
            stored["model"] == settings.embedding_model
            and int(stored["dim"]) == settings.embedding_dim
            and stored["version"] == settings.embedding_version
        ),
    }
