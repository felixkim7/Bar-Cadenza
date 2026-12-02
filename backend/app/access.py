"""Who may call the backend (T026, D038): the developer's DEV_TOKEN, and playtest codes.

A playtest code is random (80 bits) and given to one tester. The backend keeps only its
SHA-256, in the PLAYTEST_CODES setting (Render's Dashboard): comma-separated entries
`label:expiry:sha256`, the label naming the tester and the expiry a UTC date it still works
on. Removing an entry revokes the code. The game sends the code itself as its bearer
credential: with no operational store (D038), a session swapped for it would have the same
scope and lifetime, so there is no exchange.

Make a code: cd backend && uv run python -m app.access <label> [--days 14]
"""

import argparse
import base64
import hashlib
import hmac
import logging
import re
import secrets
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

log = logging.getLogger("bar_cadenza.backend")
DEV = "(developer)"  # the DEV_TOKEN's tester: not a possible label, no tester allowance
LABEL = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
DAYS = 14  # a new code's life (the user's choice, 2026-12-02)


def digest(code: str) -> str:
    """The SHA-256 of a code as typed: spaces, dashes and case do not matter."""
    plain = "".join(code.split()).replace("-", "").upper()
    return hashlib.sha256(plain.encode()).hexdigest()


def new_code() -> str:
    """16 characters of base32 (no 0, 1, 8 or 9 to mistake), in groups of four."""
    raw = base64.b32encode(secrets.token_bytes(10)).decode()
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


class Access:
    """The tester a request's Authorization header is from, if any."""

    def __init__(self, dev_token: str, codes: str, today: Callable[[], date] | None = None) -> None:
        self.dev = dev_token.strip().encode()
        self.today = today or (lambda: datetime.now(UTC).date())
        self.codes: dict[str, tuple[str, date]] = {}  # sha256 -> (label, last day)
        for n, entry in enumerate(filter(None, (e.strip() for e in codes.split(","))), 1):
            try:
                label, expiry, hashed = entry.split(":")
                if not (LABEL.match(label) and re.fullmatch(r"[0-9a-f]{64}", hashed.lower())):
                    raise ValueError
                self.codes[hashed.lower()] = (label, date.fromisoformat(expiry))
            except ValueError:  # one bad entry never locks out the others
                log.warning("PLAYTEST_CODES entry %d is not label:YYYY-MM-DD:sha256; skipped", n)

    def tester(self, authorization: str) -> str | None:
        """DEV for the developer's token, a code's label while it works, else None."""
        scheme, _, credential = authorization.partition(" ")
        if scheme != "Bearer" or not credential.strip():
            return None
        if self.dev and hmac.compare_digest(credential.encode(), self.dev):
            return DEV
        found = self.codes.get(digest(credential))
        return found[0] if found and self.today() <= found[1] else None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Make a playtest code for one tester.")
    parser.add_argument("label", help="who it is for: letters, digits, _ or -")
    parser.add_argument("--days", type=int, default=DAYS, help=f"how long it works ({DAYS})")
    args = parser.parse_args(argv)
    if not LABEL.match(args.label) or args.days < 1:
        parser.error("the label is 1-40 letters, digits, _ or -; days at least 1")
    code = new_code()
    expiry = datetime.now(UTC).date() + timedelta(days=args.days)
    print(f"Give {args.label} this code (once; it is not kept anywhere): {code}")
    print("Add this entry to PLAYTEST_CODES in Render (comma between entries):")
    print(f"{args.label}:{expiry.isoformat()}:{digest(code)}")


if __name__ == "__main__":
    main()
