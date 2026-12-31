import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.config import get_settings
from app.schemas import UserContext

bearer_scheme = HTTPBearer(auto_error=True)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> UserContext:
    settings = get_settings()
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        tenant_id = payload.get("tenant_id")
        user_id = payload.get("sub")
        if not tenant_id or not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing required tenant_id or sub claims",
            )
        return UserContext(
            tenant_id=str(tenant_id),
            user_id=str(user_id),
            roles=list(payload.get("roles", [])),
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid authentication token: {exc}",
        ) from exc


def build_scoped_thread_id(user: UserContext, client_thread_id: str) -> str:
    """Prevents cross-tenant or cross-user thread ID guessing/collisions."""
    return f"{user.tenant_id}:{user.user_id}:{client_thread_id}"
