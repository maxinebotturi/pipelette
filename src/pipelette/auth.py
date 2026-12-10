# SPDX-License-Identifier: GPL-3.0-or-later
"""Who is calling, and may they do this?

A client sends its token in the `Authorization: Bearer <token>` header.

- no token, or an unknown one: 401
- a valid token that lacks the scope a route asks for: 403
"""

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .clients import Client, ClientsFileError, ClientStore

log = logging.getLogger("pipelette")

_bearer = HTTPBearer(
    auto_error=False,
    description="A token created with `pipelette token new`.",
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def current_client(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Client:
    """Return the client owning the token of this request."""
    if credentials is None:
        raise _unauthorized("Send your token in the 'Authorization: Bearer' header.")

    store: ClientStore = request.app.state.clients
    try:
        client = store.authenticate(credentials.credentials)
    except ClientsFileError as error:
        log.error("Clients file rejected, every token is refused: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The clients file is invalid. See the service logs.",
        ) from error

    if client is None:
        raise _unauthorized("Unknown token.")
    return client


#: Use as a route parameter type to require any valid token.
CurrentClient = Annotated[Client, Depends(current_client)]


def require_scope(scope: str) -> Callable[[Client], Client]:
    """Build a dependency that lets in only the clients holding `scope`."""

    def dependency(client: CurrentClient) -> Client:
        if scope not in client.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This token lacks the '{scope}' scope.",
            )
        return client

    return dependency
