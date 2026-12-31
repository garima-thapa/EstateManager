"""Form validation helpers. Flask-free so services and the seeder can reuse them."""
import re
from datetime import date, datetime

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[+()\-.\s0-9]{7,20}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,30}$")


class BusinessError(Exception):
    """Raised when a business rule is violated (shown to the user as a flash message)."""


def validate_password(pw: str):
    """Return an error string or None."""
    if len(pw or "") < 8:
        return "Password must be at least 8 characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "Password must contain letters and at least one number."
    return None


class FormValidator:
    """Collects cleaned values and error messages while validating a form/JSON payload."""

    def __init__(self, data):
        self.data = data
        self.values = {}
        self.errors = []

    def _raw(self, name):
        v = self.data.get(name)
        if v is None:
            return ""
        return str(v).strip()

    def _fail(self, msg):
        self.errors.append(msg)

    def text(self, name, label, required=True, max_len=255):
        v = self._raw(name)
        if not v:
            if required:
                self._fail(f"{label} is required.")
            self.values[name] = None
            return None
        if len(v) > max_len:
            self._fail(f"{label} must be at most {max_len} characters.")
        self.values[name] = v
        return v

    def email(self, name, label, required=True):
        v = self.text(name, label, required)
        if v and not EMAIL_RE.match(v):
            self._fail(f"{label} is not a valid email address.")
        self.values[name] = v.lower() if v else None
        return self.values[name]

    def phone(self, name, label, required=True):
        v = self.text(name, label, required, 20)
        if v and not PHONE_RE.match(v):
            self._fail(f"{label} must be a valid phone number (digits, +, -, spaces).")
        return v

    def number(self, name, label, required=True, minimum=None, maximum=None, integer=False, default=None):
        v = self._raw(name)
        if not v:
            if required:
                self._fail(f"{label} is required.")
            self.values[name] = default
            return default
        try:
            num = int(v) if integer else float(v)
        except ValueError:
            self._fail(f"{label} must be a valid {'whole ' if integer else ''}number.")
            self.values[name] = default
            return default
        if num != num or num in (float("inf"), float("-inf")):
            self._fail(f"{label} must be a valid number.")
        if minimum is not None and num < minimum:
            self._fail(f"{label} must be at least {minimum}.")
        if maximum is not None and num > maximum:
            self._fail(f"{label} must be at most {maximum}.")
        self.values[name] = num
        return num

    def choice(self, name, label, choices, required=True, default=None):
        v = self._raw(name)
        if not v:
            if required:
                self._fail(f"{label} is required.")
            self.values[name] = default
            return default
        if v not in choices:
            self._fail(f"{label} has an invalid value.")
        self.values[name] = v
        return v

    def date(self, name, label, required=True):
        v = self._raw(name)
        if not v:
            if required:
                self._fail(f"{label} is required.")
            self.values[name] = None
            return None
        try:
            date.fromisoformat(v)
        except ValueError:
            self._fail(f"{label} must be a valid date (YYYY-MM-DD).")
        self.values[name] = v
        return v

    def time(self, name, label, required=True):
        v = self._raw(name)
        if not v:
            if required:
                self._fail(f"{label} is required.")
            self.values[name] = None
            return None
        try:
            datetime.strptime(v, "%H:%M")
        except ValueError:
            self._fail(f"{label} must be a valid time (HH:MM).")
        self.values[name] = v
        return v

    def foreign_key(self, db, name, label, table, pk, required=True):
        """Validate an integer id and check the referenced row exists."""
        v = self.number(name, label, required, minimum=1, integer=True)
        if v is not None and not db.execute(f"SELECT 1 FROM {table} WHERE {pk}=?", (v,)).fetchone():
            self._fail(f"{label} does not exist.")
        return v

    @property
    def ok(self):
        return not self.errors
