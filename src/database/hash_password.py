from argon2 import PasswordHasher

hsh = PasswordHasher()


def hash_password(password: str) -> str:
    return hsh.hash(password)


def verify_password(password, hashed_password) -> bool:
    try:
        return hsh.verify(hashed_password, password)
    except ValueError:
        return False
