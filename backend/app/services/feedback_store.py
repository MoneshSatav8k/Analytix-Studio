"""Tiny feedback persistence for AI/Genie responses.

This follows the project's existing tenant-safe patterns: feedback is stored in the user's
current tenant schema and associated with the conversation, user, and generated SQL where applicable.
"""

from __future__ import annotations

import json
from sqlalchemy.orm import Session
from sqlalchemy import text


def store_feedback(
    db: Session,
    tenant_id: str,
    user_id: str,
    conversation_id: str | None,
    message_content: str | None,
    question: str | None,
    sql: str | None,
    feedback_type: str,
    reason: str | None = None,
) -> str:
    row = db.execute(
        text(
            "INSERT INTO ai_feedback (tenant_id, user_id, conversation_id, message_content, question, sql, feedback_type, reason) "
            "VALUES (:tenant_id, :user_id, :conversation_id, :message_content, :question, :sql, :feedback_type, :reason) RETURNING id"
        ),
        {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "message_content": message_content,
            "question": question,
            "sql": sql,
            "feedback_type": feedback_type,
            "reason": reason,
        },
    ).mappings().first()
    db.commit()
    return str(row["id"])


def ensure_feedback_table(db: Session) -> None:
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS ai_feedback (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL,
                conversation_id UUID NULL,
                message_content TEXT NULL,
                question TEXT NULL,
                sql TEXT NULL,
                feedback_type TEXT NOT NULL,
                reason TEXT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
    )
    db.commit()
