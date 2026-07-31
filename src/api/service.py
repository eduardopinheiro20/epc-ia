"""Persistência compartilhada de bilhetes gerados pelo Python."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from pydantic import BaseModel

from src.db import SessionLocal, Ticket, TicketSelection


class SaveTicketRequest(BaseModel):
    ticket: dict
    mode: int = 1
    comment: str | None = None


def make_ticket_signature(ticket: dict) -> str:
    canonical = sorted(
        [
            {
                "fixture_id": selection.get("fixture_id"),
                "market_code": selection.get("market_code")
                or selection.get("market"),
            }
            for selection in ticket.get("selections", [])
        ],
        key=lambda item: (str(item["fixture_id"]), str(item["market_code"])),
    )
    raw = json.dumps(canonical, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_ticket_to_db(
    ticket: dict,
    mode: int = 1,
    status: str = "PENDING",
) -> dict:
    db = SessionLocal()
    try:
        signature = make_ticket_signature(ticket)
        existing = db.query(Ticket).filter(Ticket.signature == signature).first()
        if existing:
            return {"id": existing.id, "duplicate": True}

        row = Ticket(
            created_by="SYSTEM",
            status=status,
            final_odd=ticket["final_odd"],
            combined_prob=ticket.get("combined_prob"),
            applied_to_bankroll=False,
            signature=signature,
            meta={
                "explanation": ticket.get("explanation", []),
                "system_recommendation": ticket.get("system_recommendation"),
                "confidence_formatted": ticket.get("confidence_formatted"),
                "mode": mode,
            },
        )
        db.add(row)
        db.flush()

        for selection in ticket.get("selections", []):
            captured_at = selection.get("odd_captured_at")
            db.add(
                TicketSelection(
                    ticket_id=row.id,
                    fixture_id=selection["fixture_id"],
                    market=selection["market"],
                    market_code=selection.get("market_code"),
                    odd=selection["odd"],
                    odd_source=selection.get("odd_source"),
                    odd_captured_at=(
                        datetime.fromisoformat(captured_at)
                        if captured_at
                        else None
                    ),
                    prob=selection["prob"],
                    home_name=selection.get("home"),
                    away_name=selection.get("away"),
                )
            )

        db.commit()
        return {"id": row.id, "duplicate": False}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
