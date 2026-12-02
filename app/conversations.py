# This file acts as the data access layer from the Supabase Database for the conversation metadata

from datetime import datetime, timezone

from .vector_store import supabase


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_conversation(thread_id: str, title: str):
    response = (
        supabase.table('conversations')
        .insert({
            'thread_id': thread_id,
            'title': title
        }).execute()
    )

    return response.data


def get_conversations():
    response = (
        supabase.table('conversations')
        .select('*')
        .order('updated_at', desc=True)
        .execute()
    )

    return response.data


def get_single_conversation(thread_id: str):
    """Returns the conversation row, or None if it does not exist."""
    response = (
        supabase.table('conversations')
        .select('*')
        .eq('thread_id', thread_id)
        .limit(1)
        .execute()
    )

    return response.data[0] if response.data else None


def update_conversation(thread_id: str, title: str):
    response = (
        supabase.table('conversations')
        .update({
            'title': title,
            'updated_at': _now()
        })
        .eq('thread_id', thread_id)
        .execute()
    )

    return response.data


def touch_conversation(thread_id: str):
    """Bump updated_at so the latest chat floats to the top of the sidebar."""
    (
        supabase.table('conversations')
        .update({'updated_at': _now()})
        .eq('thread_id', thread_id)
        .execute()
    )


def conversation_exists(thread_id: str):
    response = (
        supabase.table('conversations')
        .select('thread_id')
        .eq('thread_id', thread_id)
        .execute()
    )

    return len(response.data) > 0


def delete_conversation(thread_id: str):
    response = (
        supabase.table('conversations')
        .delete()
        .eq('thread_id', thread_id)
        .execute()
    )

    return len(response.data) > 0
