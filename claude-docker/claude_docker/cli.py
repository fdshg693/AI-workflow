"""Run Claude on the committed snapshot of a Git worktree.

``claude-docker init`` creates the config from the example.
``claude-docker build`` builds the Docker image.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .config import IMAGE, PLACES, ROOT, Config
from .runner import DockerRunError, run


def _init(argv: list[str]) -> int:
    argparse.ArgumentParser(
        prog="claude-docker init", description=f"Create {PLACES.config_candidates()[0]}"
    ).parse_args(argv)
    try:
        print("\n".join(PLACES.init()))
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _build(argv: list[str]) -> int:
    argparse.ArgumentParser(
        prog="claude-docker build", description=f"Build the image {IMAGE} from {ROOT}"
    ).parse_args(argv)
    try:
        return subprocess.run(["docker", "build", "-t", IMAGE, str(ROOT)]).returncode
    except OSError as exc:
        print(f"Could not start docker: {exc}", file=sys.stderr)
        return 1


COMMANDS = {"init": _init, "build": _build}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in COMMANDS:
        return COMMANDS[argv[0]](argv[1:])
    parser = argparse.ArgumentParser(
        prog="claude-docker",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--prompt-file", required=True, type=Path)
    parser.add_argument(
        "--config", type=Path, help=f"Default: ${PLACES.variable}, then the config made by init"
    )
    parser.add_argument("--model", help="Model alias from the config")
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument(
        "--output-dir", required=True, type=Path, help="A new directory for result, log and patch"
    )
    args = parser.parse_args(argv)
    try:
        path = PLACES.find_config(args.config)
        print(f"設定: {path}", file=sys.stderr)
        config = Config.load(path)
        alias = args.model or config.default_model
        if alias not in config.models:
            raise ValueError(f"{path}: unknown model alias {alias!r}")
        prompt = args.prompt_file.read_text(encoding="utf-8")
        args.output_dir.mkdir()
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")

    try:
        result = run(
            args.source,
            prompt=prompt,
            alias=alias,
            model=config.models[alias].id,
            limits=config.limits,
            revision=args.revision,
        )
        status = {
            "returncode": result.returncode,
            "subtype": result.subtype,
            "session_id": result.session_id,
            "last_text": result.last_text,
        }
        (args.output_dir / "run.log").write_text(result.log, encoding="utf-8")
        if result.patch:
            (args.output_dir / "changes.patch").write_bytes(result.patch)
    except (DockerRunError, OSError, ValueError) as exc:
        status = {"returncode": 1, "subtype": "runner_error", "detail": str(exc)}
        (args.output_dir / "run.log").write_text(str(exc) + "\n", encoding="utf-8")
    encoded = json.dumps(status, ensure_ascii=False)
    (args.output_dir / "result.json").write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return status["returncode"]


if __name__ == "__main__":
    sys.exit(main())
