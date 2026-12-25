"""Image proxy route: serve validated, cached images from TMDB/fanart.tv."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from all_togetharr.platform import image_proxy
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role

router = APIRouter(prefix="/api/v1", tags=["images"])


@router.get(
    "/images",
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def get_image_route(
    request: Request,
    src: Annotated[str, Query(min_length=1, max_length=2048)],
    size: Annotated[Literal["preview", "full"], Query()] = "preview",
):
    config_dir = request.app.state.settings.config_dir
    try:
        content, content_type, etag = image_proxy.get_image(src, size, config_dir)
    except image_proxy.ImageProxyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None

    if_none_match = request.headers.get("if-none-match")
    if if_none_match:
        candidates = {etag, f'"{etag}"', f'W/"{etag}"', f'W/{etag}'}
        for part in if_none_match.split(","):
            if part.strip() in candidates:
                return Response(
                    status_code=status.HTTP_304_NOT_MODIFIED,
                    headers={"ETag": f'"{etag}"'},
                )

    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": image_proxy.CACHE_CONTROL,
            "ETag": f'"{etag}"',
        },
    )
