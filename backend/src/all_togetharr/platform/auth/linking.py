"""Shared rules for linking and unlinking media server accounts."""

from sqlalchemy.orm import Session

from all_togetharr.media_server.servers import linked_user_id, server_name
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.media_server.silo import sign_out_silo
from all_togetharr.platform.auth.models import AuthSource, User
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError


class LinkChangeRefused(ValueError):
    """A link change is refused; the message is safe to return to the person."""


def check_link_change_allowed(
    db: Session,
    user: User,
    kind: str,
    *,
    new_id: str | None,
    admin: bool = False,
) -> None:
    """Refuse removing or replacing a link the account cannot lose.

    ``new_id`` is the id to link to, or ``None`` to unlink. Raises
    ``LinkChangeRefused`` when the link was how the account was created
    (``auth_source`` is this server), or when the person has no password here
    and this is their link to the active server. Setting a first link and
    re-linking the same id are allowed.
    """
    current = linked_user_id(user, kind)
    changing = new_id is None or new_id != current
    if not changing:
        return

    name = server_name(kind)
    if user.auth_source == AuthSource(kind):
        if admin:
            message = f"This user signs in with {name}; their {name} link can't change."
        else:
            message = f"This account signs in with {name}; its link can't change."
        raise LinkChangeRefused(message)

    active = get_media_server_config(db)
    if (
        user.password_hash is None
        and current is not None
        and active is not None
        and active.kind == kind
    ):
        if admin:
            message = (
                f"This user has no password here; their link to the active "
                f"{name} server can't be removed or replaced."
            )
        else:
            message = (
                f"This account has no password here; its link to the active "
                f"{name} server can't be removed or replaced."
            )
        raise LinkChangeRefused(message)


def sign_out_stored_silo_token(
    secret_box: SecretBox,
    base_url: str | None,
    encrypted_token: str | None,
) -> None:
    """Decrypt a stored Silo token and ask Silo to sign it out, best effort."""
    if not base_url or not encrypted_token:
        return
    try:
        token = secret_box.decrypt(encrypted_token)
    except SecretDecryptError:
        return
    sign_out_silo(base_url, token)
