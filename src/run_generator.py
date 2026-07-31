"""Executa a geração diária usando o mesmo contrato da API."""

from src.api.service import save_ticket_to_db
from src.core.generator import find_ticket_for_target


def generate_daily_ticket():
    print("=== EPC-IA :: Gerando bilhete diário ===")
    response = find_ticket_for_target(days=7, target_odd=1.15)

    if not response.get("found"):
        print(response.get("message", "Nenhum bilhete encontrado."))
        print("Motivo:", response.get("reason"))
        return None

    ticket = response["ticket"]
    saved = save_ticket_to_db(ticket, mode=1)
    print(
        "Bilhete salvo."
        if not saved["duplicate"]
        else "O mesmo bilhete já estava salvo."
    )
    print("Ticket ID =", saved["id"])
    return ticket


if __name__ == "__main__":
    generate_daily_ticket()
