from fastapi import APIRouter

from ..services.curriculum import catalog_payload

router = APIRouter(prefix="/api/v1", tags=["curriculum"])


@router.get("/curriculum")
def get_curriculum_catalog():
    """Return the public, versioned curriculum catalog used by all session clients."""
    return catalog_payload()
