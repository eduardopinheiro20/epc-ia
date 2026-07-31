"""Atalho de linha de comando para diagnosticar a geração de bilhete."""

import json

from src.core.generator import find_ticket_for_target


def main() -> None:
    response = find_ticket_for_target(days=7, target_odd=1.15)
    print(json.dumps(response, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
