from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from telethon.errors import ChatForwardsRestrictedError
import config
from src.utils import split_text_chunks, is_date_in_range
from src.sender import send_message_safe, send_file_safe

def test_split_text_chunks():
    text = ("word " * 1000).strip()
    assert len(text) > 4096
    chunks = split_text_chunks(text, 4096)
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)
    assert " ".join(chunks) == text

def test_is_date_in_range_naive_datetime():
    with patch.object(config, "START_DATE", "2026-01-01"), \
         patch.object(config, "END_DATE", "2026-01-10"):
        naive_inside = datetime(2026, 1, 5, 12, 0)
        naive_outside = datetime(2025, 12, 31, 23, 59)
        assert is_date_in_range(naive_inside) is True
        assert is_date_in_range(naive_outside) is False

@pytest.mark.asyncio
async def test_send_message_safe_splits_over_4096():
    client = MagicMock()
    sent_ids = iter([10, 11, 12])

    async def fake_send(entity, **kwargs):
        m = MagicMock()
        m.id = next(sent_ids)
        return m

    client.send_message = AsyncMock(side_effect=fake_send)
    long_text = "A" * 4200

    with patch("src.sender.apply_delay", AsyncMock()):
        first = await send_message_safe(client, 123, message=long_text)
        assert first.id == 10
        assert client.send_message.await_count == 2
        second_call = client.send_message.await_args_list[1].kwargs
        assert second_call["reply_to"] == 10

@pytest.mark.asyncio
async def test_send_file_safe_restricted_no_bypass_fails_fast():
    client = MagicMock()
    client.send_file = AsyncMock(side_effect=ChatForwardsRestrictedError(None))

    with patch.object(config, "BYPASS_RESTRICTED_MEDIA", False), \
         patch.object(config, "MAX_RETRIES", 3):
        with pytest.raises(ChatForwardsRestrictedError):
            await send_file_safe(client, 123, MagicMock(), caption="test")
        assert client.send_file.await_count == 1

@pytest.mark.asyncio
async def test_get_total_messages_count_empty_total_list():
    from telethon.helpers import TotalList
    from src.cloner import get_total_messages_count

    empty_total = TotalList()
    empty_total.total = 6500

    client = MagicMock()
    client.get_messages = AsyncMock(return_value=empty_total)

    count = await get_total_messages_count(client, -1001234567)
    assert count == 6500
    client.iter_messages.assert_not_called()

def test_reply_map_persistence(tmp_path):
    from src.progress import save_reply_map, load_reply_map, clear_reply_map
    reply_file = str(tmp_path / "reply_map.json")
    with patch.object(config, "REPLY_MAP_FILE", reply_file):
        assert load_reply_map() == {}
        save_reply_map({101: 501, 102: 502})
        assert load_reply_map() == {101: 501, 102: 502}
        clear_reply_map()
        assert load_reply_map() == {}

@pytest.mark.asyncio
async def test_resolve_entity_arg_variants():
    from src.dialog_search import resolve_entity_arg
    client = MagicMock()
    client.get_me = AsyncMock(return_value="ME")
    client.get_entity = AsyncMock(return_value="ENTITY")

    assert await resolve_entity_arg(client, "saved") == "ME"

    await resolve_entity_arg(client, "https://t.me/c/123456789/42")
    client.get_entity.assert_awaited_with(-100123456789)

    await resolve_entity_arg(client, "https://t.me/mychannel/99?single")
    client.get_entity.assert_awaited_with("mychannel")

def test_apply_proxy_arg():
    from main import _apply_proxy_arg
    with patch.object(config, "USE_PROXY", True), \
         patch.object(config, "PROXY_TYPE", "HTTP"), \
         patch.object(config, "PROXY_HOST", ""), \
         patch.object(config, "PROXY_PORT", 0), \
         patch.object(config, "PROXY_USERNAME", None), \
         patch.object(config, "PROXY_PASSWORD", None):
        _apply_proxy_arg("socks5://user:pass@127.0.0.1:1080")
        assert config.USE_PROXY is True
        assert config.PROXY_TYPE == "SOCKS5"
        assert config.PROXY_HOST == "127.0.0.1"
        assert config.PROXY_PORT == 1080
        assert config.PROXY_USERNAME == "user"
        assert config.PROXY_PASSWORD == "pass"

        _apply_proxy_arg("none")
        assert config.USE_PROXY is False
