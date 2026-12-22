"""Exception hierarchy. Each carries an HTTP status so the API layer can map it directly."""

from __future__ import annotations


class LiteBricksError(Exception):
    status_code = 500
    error_code = "INTERNAL_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class BadRequest(LiteBricksError):
    status_code = 400
    error_code = "BAD_REQUEST"


class InvalidName(BadRequest):
    error_code = "INVALID_PARAMETER_VALUE"


class Unauthenticated(LiteBricksError):
    status_code = 401
    error_code = "UNAUTHENTICATED"


class PermissionDenied(LiteBricksError):
    status_code = 403
    error_code = "PERMISSION_DENIED"


class NotFound(LiteBricksError):
    status_code = 404
    error_code = "RESOURCE_DOES_NOT_EXIST"


class AlreadyExists(LiteBricksError):
    status_code = 409
    error_code = "RESOURCE_ALREADY_EXISTS"


class Conflict(LiteBricksError):
    status_code = 409
    error_code = "CONFLICT"


class UnsupportedSql(BadRequest):
    error_code = "UNSUPPORTED_SQL"


def sql_error(text: str) -> BadRequest:
    """An error of DuckDB in words for the user. Its own advice is about settings that users cannot change."""
    if "interrupted" in text.lower():
        return BadRequest("Query cancelled: exceeded the time limit")
    if "Out of Memory Error" in text or "No space left on device" in text:
        return BadRequest(
            "The query needs more memory than a task may use, and there is not enough free disk space for the rest."
            " Select fewer columns or rows, or work in parts, for example month by month"
        )
    return BadRequest(f"SQL error: {text}")
