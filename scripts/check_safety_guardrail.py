import argparse

from app.config import get_settings
from app.guardrails.jev_safety import JevSafetyGuardrail
from app.observability.logging import configure_logging


def main() -> int:
    configure_logging()
    parser = argparse.ArgumentParser(
        description="Check one synthetic message with JEV safety through OpenRouter"
    )
    parser.add_argument("message")
    parser.add_argument(
        "--output", action="store_true", help="Check generated output instead of input"
    )
    args = parser.parse_args()

    settings = get_settings()
    guardrail = JevSafetyGuardrail(settings)
    decision = (
        guardrail.check_output(args.message)
        if args.output
        else guardrail.check(args.message)
    )
    print(decision.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
