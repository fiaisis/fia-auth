"""Internal Models to help abstract and encapsulate the authentication process"""

import enum
from dataclasses import dataclass

from pydantic import BaseModel

from fia_auth.db import is_staff_user
from fia_auth.roles import is_instrument_scientist


def parse_user_number(value: object) -> int:
    """Return the integer value of a user number from UOWS or a signed token."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("User number must be an integer or an ASCII decimal string")


class UserCredentials(BaseModel):
    """Pydantic model for user credentials. Allows FastAPI to validate the object recieved in the login endpoint"""

    username: str
    password: str


class Role(enum.Enum):
    """Role Enum to differentiate between user and staff. It is assumed staff will see all data"""

    STAFF = "staff"
    USER = "user"


@dataclass
class User:
    """Internal User Model for packing JWTs"""

    user_number: int
    username: str

    @property
    def role(self) -> Role:
        """
        Determine and determine the role of the user based on their usernumber
        :return:
        """
        if is_staff_user(self.user_number) or is_instrument_scientist(self.user_number):
            return Role.STAFF
        return Role.USER


class MaintenanceState(BaseModel):
    """Model for maintenance response."""

    show: bool
    message: str


class ScheduledMaintenanceState(BaseModel):
    """Model for scheduled maintenance response."""

    show: bool
    message: str
