"""FastAPI dependencies for authentication and role checks."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.sessions import SESSION_COOKIE, get_session_user
from all_togetharr.platform.db import get_session

ROLE_RANKS = {
    Role.VIEWER: 0,
    Role.REQUESTER: 1,
    Role.MANAGER: 2,
    Role.ADMIN: 3,
}

# Whose page a change was made on. Another tab may have signed in someone else since then.
# It can only refuse a request; who is signed in still comes from the session alone.
PAGE_USER_HEADER = "X-Page-User"
OTHER_USER_MESSAGE = "Someone else is signed in now. Nothing was saved."


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> User:
    cookie = request.cookies.get(SESSION_COOKIE)
    if not cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    user = get_session_user(db, cookie)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    page_user = request.headers.get(PAGE_USER_HEADER)
    if page_user is not None and page_user != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=OTHER_USER_MESSAGE,
        )
    return user


def require_role(role: Role):
    def _checker(
        user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if ROLE_RANKS[user.role] < ROLE_RANKS[role]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role",
            )
        return user

    return _checker
