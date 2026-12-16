from typing import Annotated

from fastapi import Depends

from platform_core.identity.entities import PlatformRole
from platform_core.platform.http.auth import Principal, authenticate_request, require_role

CurrentUser = Annotated[Principal, Depends(authenticate_request)]
PlatformAdmin = Annotated[Principal, Depends(require_role(PlatformRole.PLATFORM_ADMIN))]
