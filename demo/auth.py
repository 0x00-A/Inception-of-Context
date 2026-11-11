import hashlib

TOKEN_TTL = 3600

class AuthService:
    """Example service for validating user tokens."""
    def authenticate(self, token: str) -> bool:
        return self.verify_token(token)

    @staticmethod
    def verify_token(token: str) -> bool:
        return bool(token)


def check_login(username: str) -> bool:
    return bool(username)
