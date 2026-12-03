#!/usr/bin/env python3
"""Prompt for an administrator password and print its Argon2id hash."""

from getpass import getpass

from argon2 import PasswordHasher


def main() -> None:
    password = getpass("Administrator password: ")
    confirmation = getpass("Confirm password: ")
    if not password:
        raise SystemExit("Password must not be empty.")
    if password != confirmation:
        raise SystemExit("Passwords did not match.")
    print("ADMIN_PASSWORD_HASH=" + PasswordHasher().hash(password))


if __name__ == "__main__":
    main()
