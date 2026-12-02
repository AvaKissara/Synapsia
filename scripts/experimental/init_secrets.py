"""Create missing local experimental credentials; never rotate existing ones."""

import os
from pathlib import Path
import secrets


ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / ".local" / "secrets"
NAMES = (
    "internal_db_password",
    "target_admin_password",
    "target_writer_password",
    "rabbitmq_password",
)


def main() -> None:
    DIRECTORY.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in NAMES:
        path = DIRECTORY / name
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not path.is_file() or path.stat().st_size == 0:
                raise SystemExit(f"Credential file is not a non-empty file: {path}")
            print(f"Preserved: {name}")
            continue
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(secrets.token_hex(32) + "\n")
        print(f"Created: {name}")
    print("Credential values are not displayed.")


if __name__ == "__main__":
    main()
