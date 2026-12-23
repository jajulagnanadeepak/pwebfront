"""Maintenance commands. Run with `python -m app.cli --help`."""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.crypto import SecretBox
from app.db.session import get_sessionmaker
from app.models import User
from app.models.enums import UserRole
from app.services import fixtures, github_accounts, webhooks
from app.services.accounts import set_password
from app.services.audit import Actor, record
from app.services.variables import rotate_keys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pweb")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "rotate-keys",
        help="re-encrypt variables, GitHub tokens and webhook secrets with PWEB_ENCRYPTION_KEY",
    )
    for name, text in (
        ("reset-password", "set a new password for an account"),
        ("seed", "add labelled sample projects to an account"),
        ("unseed", "remove the sample projects from an account"),
    ):
        commands.add_parser(name, help=text).add_argument("--email", required=True)
    role = commands.add_parser(
        "set-role", help="make an account an administrator or a member (to recover access)"
    )
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, choices=[r.value for r in UserRole])
    args = parser.parse_args(argv)

    with get_sessionmaker()() as db:
        if args.command == "rotate-keys":
            box = SecretBox.from_settings(get_settings())
            count = rotate_keys(db, box)
            tokens = github_accounts.rotate_tokens(db, box)
            hooks = webhooks.rotate_secrets(db, box)
            print(
                f"Re-encrypted {count} variables, {tokens} GitHub links and "
                f"{hooks} webhook secrets."
            )
            return 0

        user = db.scalar(select(User).where(User.email == args.email.lower()))
        if user is None:
            print("No account has that email.", file=sys.stderr)
            return 1

        if args.command == "set-role":
            new_role = UserRole(args.role)
            if user.role == new_role:
                print(f"{user.email} is already {new_role.value}.")
                return 0
            if new_role == UserRole.MEMBER:
                others = db.scalar(
                    select(func.count(User.id)).where(
                        User.role == UserRole.ADMIN, User.is_active.is_(True), User.id != user.id
                    )
                )
                if not others:
                    print(
                        "That is the only administrator; make another one first.", file=sys.stderr
                    )
                    return 1
            # The role is read on every request, so it applies to open sessions at once.
            user.role = new_role
            record(
                db,
                "user.role_changed",
                f"{user.email} made {new_role.value} from the command line",
                role=new_role.value,
            )
            db.commit()
            print(f"{user.email} is now {new_role.value}.")
        elif args.command == "reset-password":
            password = getpass.getpass("New password (10 to 128 characters): ")
            if not 10 <= len(password) <= 128:
                print("The password must have 10 to 128 characters.", file=sys.stderr)
                return 1
            set_password(db, user, password)
            record(db, "account.password_reset", "Password reset from the CLI", actor=Actor(user))
            db.commit()
            print("Password changed. Every session of this account has ended.")
        elif args.command == "seed":
            if get_settings().environment == "production":
                print("Sample data is only for development.", file=sys.stderr)
                return 1
            print(f"Added {fixtures.seed(db, user)} sample projects.")
        else:
            print(f"Removed {fixtures.unseed(db, user)} sample projects.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
