"""Run Claude on the committed snapshot of a Git worktree."""

import argparse
import json
import sys
from pathlib import Path

from .config import ROOT, Config
from .runner import DockerRunError, run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--prompt-file", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=ROOT / "config.toml")
    parser.add_argument("--model", help="Model alias from the config")
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument(
        "--output-dir", required=True, type=Path, help="A new directory for result, log and patch"
    )
    args = parser.parse_args()
    try:
        config = Config.load(args.config)
        alias = args.model or config.default_model
        if alias not in config.models:
            raise ValueError(f"{args.config.resolve()}: unknown model alias {alias!r}")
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
