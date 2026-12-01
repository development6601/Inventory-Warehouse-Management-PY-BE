"""Public validation copy for API responses.

Messages name the field and the rule that failed. They never repeat the
submitted value, a parser fragment, or a regular expression.
"""

from __future__ import annotations

from decimal import Decimal

EMAIL_EXAMPLE = "name@example.com"

_SENSITIVE_FIELDS = {
    "password",
    "old_password",
    "new_password",
    "token",
    "refresh_token",
    "access_token",
}

_ACRONYMS = {
    "id": "ID",
    "sku": "SKU",
    "url": "URL",
    "urls": "URLs",
}


def field_label(field: str) -> str:
    if not field or field == "request":
        return "Request"
    parts = [part for part in field.split(".") if part and not part.isdigit()]
    if not parts:
        return "Request"
    words = parts[-1].replace("_", " ").split()
    if words and words[0].lower() == "is" and len(words) > 1:
        words = words[1:]
    rendered: list[str] = []
    for index, word in enumerate(words):
        acronym = _ACRONYMS.get(word.lower())
        if acronym:
            rendered.append(acronym)
        elif index == 0:
            rendered.append(word.capitalize())
        else:
            rendered.append(word.lower())
    return " ".join(rendered)


def email_format_message(reason: str) -> str:
    """Map a library email error to a specific message without echoing input."""
    text = (reason or "").lower()
    example = f"(example: {EMAIL_EXAMPLE})"

    if (
        "must have an @-sign" in text
        or "full-width" in text
        or "small commercial at" in text
        or "no @-sign" in text
    ):
        return f"Email must include an @ symbol {example}."
    if "something before the @-sign" in text:
        return f"Email must include a name before the @ symbol {example}."
    if "something after the @-sign" in text:
        return f"Email must include a domain after the @ symbol {example}."
    if "should have a period" in text or "not valid. it should have a period" in text:
        return f"Email domain must include a dot, such as .com {example}."
    if "top-level domain" in text or "reserved name" in text:
        return f"Email must use a real domain ending, such as .com {example}."
    if "two periods" in text:
        return "Email cannot contain two dots in a row."
    if "period immediately after the @-sign" in text:
        return "Email cannot have a dot immediately after the @ symbol."
    if "period immediately before the @-sign" in text:
        return "Email cannot have a dot immediately before the @ symbol."
    if "cannot start with a period" in text:
        return "Email cannot start with a dot."
    if "cannot end with a period" in text or "cannot end with a hyphen" in text:
        return "Email cannot end with a dot or a hyphen."
    if "hyphen" in text:
        return "Email domain cannot start with a hyphen or place a hyphen next to a dot."
    if "space" in text:
        return f"Email cannot contain spaces {example}."
    if "invalid characters" in text:
        invalid_part = text.split("invalid characters", 1)[-1]
        if "'@'" in invalid_part or '"@"' in invalid_part:
            return f"Email must contain exactly one @ symbol {example}."
        return (
            "Email contains a character that is not allowed. "
            f"Use letters, numbers, and a normal address {example}."
        )
    if (
        "invalid character" in text
        or "unsafe character" in text
        or "internationalized" in text
    ):
        return (
            "Email contains a character that is not allowed. "
            f"Use letters, numbers, and a normal address {example}."
        )
    if "too long" in text:
        return "Email must be 255 characters or fewer."
    if "angle bracket" in text or "display name" in text:
        return f"Enter the email address only, without a display name {example}."
    # Last resort: still professional and specific enough for clients
    return (
        "Email format is not valid. Use a full address with @ and a domain "
        f"{example}."
    )


def public_validation_errors(raw_errors: list) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for err in raw_errors:
        item = _format_one(err)
        key = (item["field"], item["message"])
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return cleaned


def public_validation_detail(errors: list[dict[str, str]]) -> str:
    if not errors:
        return "Request could not be processed. Check the submitted values and try again."
    if len(errors) == 1:
        return errors[0]["message"]
    # Keep every rule visible in `errors`; detail stays readable in Swagger.
    return " ".join(item["message"] for item in errors)


def _format_one(err: dict) -> dict[str, str]:
    loc = err.get("loc") or ()
    parts = [
        str(part)
        for part in loc
        if part not in ("body", "query", "path", "header", "cookie")
    ]
    field = ".".join(parts) or "request"
    return {"field": field, "message": _message_for(field, err)}


def _message_for(field: str, err: dict) -> str:
    kind = str(err.get("type") or "")
    ctx = err.get("ctx") or {}
    label = field_label(field)
    leaf = field.split(".")[-1] if field else ""

    if kind in {"value_error", "assertion_error"}:
        return _custom_message(label, str(err.get("msg") or ""))

    if kind in {"json_invalid", "json_type"} or field == "request" and kind == "missing":
        return "Request body must be valid JSON."

    if leaf in _SENSITIVE_FIELDS and leaf in {"token", "refresh_token", "access_token"}:
        if kind == "missing":
            return f"{label} is required."
        return f"{label} is not valid."

    if leaf == "email":
        if kind == "missing":
            return "Email is required."
        if kind == "string_too_short":
            submitted = err.get("input")
            if not isinstance(submitted, str) or not submitted.strip():
                return "Email is required."
            return (
                "Email must include an @ symbol and a domain "
                f"(example: {EMAIL_EXAMPLE})."
            )
        if kind == "string_too_long":
            return "Email must be 255 characters or fewer."
        if kind in {"string_type", "string_unicode"}:
            return f"Email must be text (example: {EMAIL_EXAMPLE})."
        # Any other email field type error — never leak raw parser text
        return (
            "Email format is not valid. Use a full address with @ and a domain "
            f"(example: {EMAIL_EXAMPLE})."
        )

    if leaf == "phone" and kind in {"string_too_short", "string_too_long"}:
        return (
            "Phone number must have 10 to 15 digits, or start with + and a country code "
            "(example: 9876543210 or +919876543210)."
        )

    if kind == "missing":
        return f"{label} is required."
    if kind == "extra_forbidden":
        return f"{label} is not a recognized field."

    if kind == "string_too_short":
        minimum = _number(ctx.get("min_length"))
        if minimum in {None, "1"}:
            return f"{label} is required."
        if leaf in {"password", "new_password", "old_password"}:
            return (
                f"{label} must be at least {minimum} characters and include "
                "one uppercase letter, one lowercase letter, one number, "
                "and one special character."
            )
        return f"{label} must be at least {minimum} characters."
    if kind == "string_too_long":
        return f"{label} must be {_number(ctx.get('max_length'))} characters or fewer."
    if kind == "string_pattern_mismatch":
        return f"{label} is not in the correct format."
    if kind in {"string_type", "string_unicode"}:
        return f"{label} must be text."

    if kind in {"too_short"}:
        minimum = _number(ctx.get("min_length"))
        if minimum in {None, "1"}:
            return f"{label} must include at least one item."
        return f"{label} must include at least {minimum} items."
    if kind == "too_long":
        maximum = _number(ctx.get("max_length"))
        return f"{label} must include at most {maximum} items."

    if kind in {"int_parsing", "int_type", "int_from_float"}:
        return f"{label} must be a whole number."
    if kind in {
        "float_parsing",
        "float_type",
        "decimal_parsing",
        "decimal_type",
        "finite_number",
    }:
        return f"{label} must be a number."
    if kind == "decimal_max_places":
        return f"{label} must have at most {_number(ctx.get('decimal_places'))} decimal places."
    if kind in {"decimal_max_digits", "decimal_whole_digits"}:
        return f"{label} must have at most {_number(ctx.get('max_digits') or ctx.get('whole_digits'))} digits."
    if kind == "greater_than_equal":
        return f"{label} must be {_number(ctx.get('ge'))} or greater."
    if kind == "greater_than":
        return f"{label} must be greater than {_number(ctx.get('gt'))}."
    if kind == "less_than_equal":
        return f"{label} must be {_number(ctx.get('le'))} or less."
    if kind == "less_than":
        return f"{label} must be less than {_number(ctx.get('lt'))}."
    if kind == "multiple_of":
        return f"{label} must be a multiple of {_number(ctx.get('multiple_of'))}."

    if kind in {"bool_parsing", "bool_type"}:
        return f"{label} must be true or false."
    if kind in {"uuid_parsing", "uuid_type"}:
        return f"{label} must be a valid ID."
    if kind in {"date_parsing", "date_type", "date_from_datetime_parsing"}:
        return f"{label} must be a valid date (YYYY-MM-DD)."
    if "datetime" in kind or kind.startswith("time_"):
        return f"{label} must be a valid date and time."
    if kind in {"enum", "literal_error"}:
        expected = _clean_expected(ctx.get("expected"))
        if expected:
            return f"{label} must be {expected}."
        return f"{label} is not an allowed value."
    if kind in {"list_type", "set_type", "tuple_type"}:
        return f"{label} must be a list."
    if kind in {"dict_type", "model_attributes_type", "model_type"}:
        return f"{label} must be an object."
    if kind in {"url_parsing", "url_type", "url_scheme"}:
        return f"{label} must be a valid http or https URL."

    return f"{label} is invalid."


def _custom_message(label: str, raw: str) -> str:
    message = raw.strip()
    for prefix in ("Value error, ", "Assertion failed, "):
        if message.startswith(prefix):
            message = message[len(prefix) :].strip()
    lowered = message.lower()
    if lowered.startswith("this field"):
        rest = message[len("This field") :].strip()
        if rest:
            return f"{label} {rest[0].lower()}{rest[1:]}"
        return f"{label} is invalid."
    if not message:
        return f"{label} is invalid."
    if message[-1] not in ".!?":
        return f"{message}."
    return message


def _number(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return str(int(value))
        return format(value, "f")
    return str(value)


def _clean_expected(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.replace("'", "").split())
