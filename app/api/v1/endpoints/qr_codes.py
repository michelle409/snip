import io
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from ....database.session import get_db
from ....core.dependencies import get_current_user
from ....services.qr_service import get_qr_bytes, qr_exists_in_minio, generate_and_store_qr
from .links import get_link_or_404, require_link_read_access

router = APIRouter()


@router.get("/links/{link_id}/qr.png")
async def qr_png(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    await require_link_read_access(db, current_user, link)

    if not qr_exists_in_minio(link.code, "png"):
        generate_and_store_qr(link.code)

    image_bytes = get_qr_bytes(link.code, "png")
    return StreamingResponse(io.BytesIO(image_bytes), media_type="image/png")


@router.get("/links/{link_id}/qr.svg")
async def qr_svg(link_id: int, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    link = await get_link_or_404(db, link_id)
    await require_link_read_access(db, current_user, link)

    if not qr_exists_in_minio(link.code, "svg"):
        generate_and_store_qr(link.code)

    image_bytes = get_qr_bytes(link.code, "svg")
    return StreamingResponse(io.BytesIO(image_bytes), media_type="image/svg+xml")
