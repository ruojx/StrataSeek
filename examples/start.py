"""Start the local StrataSeek demo from the repository root on Windows, macOS or Linux."""

import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ("travel-guide/observatory.md", "corp-policy/travel.md", "internal-notes/onboarding.md")


def prepare_env() -> None:
    env = Path(".env")
    if env.exists():
        return
    template = Path(".env.example").read_text(encoding="utf-8")
    content = template.replace(
        "POSTGRES_PASSWORD=\n", f"POSTGRES_PASSWORD={secrets.token_hex(24)}\n"
    )
    with env.open("x", encoding="utf-8", newline="\n") as f:
        if os.name == "posix":
            env.chmod(0o600)
        f.write(content)


def main() -> None:
    os.chdir(ROOT)
    prepare_env()
    from strataseek.infra.settings import get_settings

    s = get_settings()
    if (
        s.embed_backend != "fake"
        or s.rerank_backend != "noop"
        or s.app_env != "development"
        or (s.postgres_host, s.postgres_port, s.postgres_db) != ("localhost", 15433, "strataseek")
        or (s.redis_host, s.redis_port) != ("localhost", 16380)
    ):
        raise SystemExit("此脚本只适用于默认本地演示配置，请检查 .env 和环境变量。")

    compose = ["docker", "compose"]
    subprocess.run([*compose, "up", "-d", "--wait", "postgres", "redis"], check=True)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    for name in SAMPLES:
        dest = Path("corpus") / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes((Path("examples") / name).read_bytes())
    subprocess.run([sys.executable, "-m", "strataseek.scripts.ingest_corpus"], check=True)
    # Pass UTF-8 bytes directly to psql, independent of shell encodings and redirection syntax.
    subprocess.run(
        [
            *compose,
            "exec",
            "-T",
            "postgres",
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "strataseek",
            "-d",
            "strataseek",
        ],
        input=Path("examples/facts.sql").read_bytes(),
        check=True,
    )
    subprocess.run([*compose, "up", "-d", "--build", "--wait", "api"], check=True)
    with urlopen("http://127.0.0.1:18000/healthz", timeout=10) as response:
        print(response.read().decode("utf-8"))
    print("StrataSeek: http://127.0.0.1:18000/web/")


if __name__ == "__main__":
    main()
