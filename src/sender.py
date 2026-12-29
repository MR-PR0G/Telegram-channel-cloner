import os
import asyncio
from telethon import TelegramClient
from telethon.errors import FloodWaitError, ChatForwardsRestrictedError
import config
from src.utils import apply_delay, truncate_caption, split_text_chunks
from src.logger import get_logger

logger = get_logger()

async def send_message_safe(client: TelegramClient, entity, **kwargs) -> any:
    if config.DESTINATION_TOPIC_ID and ('reply_to' not in kwargs or kwargs.get('reply_to') is None):
        kwargs['reply_to'] = config.DESTINATION_TOPIC_ID

    message_text = kwargs.get("message")
    if isinstance(message_text, str) and len(message_text) > 4096:
        chunks = split_text_chunks(message_text, 4096)
        first_sent = None
        last_sent_id = kwargs.get("reply_to")
        base_kwargs = {k: v for k, v in kwargs.items() if k not in ("message", "formatting_entities")}
        for chunk in chunks:
            sent = await send_message_safe(client, entity, message=chunk, **{**base_kwargs, "reply_to": last_sent_id})
            if first_sent is None:
                first_sent = sent
            if sent and hasattr(sent, "id"):
                last_sent_id = sent.id
        return first_sent

    retries = 0
    while retries <= config.MAX_RETRIES:
        try:
            sent_msg = await client.send_message(entity, **kwargs)
            await apply_delay()
            return sent_msg
        except FloodWaitError as e:
            logger.warning(f"FloodWait encountered: sleeping for {e.seconds} seconds.")
            await asyncio.sleep(e.seconds)
            continue
        except Exception as e:
            retries += 1
            logger.error(f"Message send error (attempt {retries}/{config.MAX_RETRIES}): {e}")
            if retries > config.MAX_RETRIES:
                raise e
            await asyncio.sleep(1.0)

async def _download_and_send_fallback(client: TelegramClient, entity, file, **kwargs) -> any:
    logger.info("Source channel has content protection enabled. Downloading and uploading...")
    os.makedirs(config.TEMP_DOWNLOAD_DIR, exist_ok=True)
    if isinstance(file, list):
        downloaded = []
        try:
            for item in file:
                while True:
                    try:
                        path = await client.download_media(item, file=config.TEMP_DOWNLOAD_DIR)
                        break
                    except FloodWaitError as e:
                        await asyncio.sleep(e.seconds)
                if path:
                    downloaded.append(path)
            if downloaded:
                while True:
                    try:
                        sent_msg = await client.send_file(entity, downloaded, **kwargs)
                        break
                    except FloodWaitError as e:
                        await asyncio.sleep(e.seconds)
                await apply_delay()
                return sent_msg
        finally:
            for p in downloaded:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
    else:
        path = None
        try:
            while True:
                try:
                    path = await client.download_media(file, file=config.TEMP_DOWNLOAD_DIR)
                    break
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds)
            if path:
                while True:
                    try:
                        sent_msg = await client.send_file(entity, path, **kwargs)
                        break
                    except FloodWaitError as e:
                        await asyncio.sleep(e.seconds)
                await apply_delay()
                return sent_msg
        finally:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
    return None

async def _send_overflow_caption(client: TelegramClient, entity, sent_msg, overflow_text: str) -> None:
    if not overflow_text or not config.SPLIT_LONG_CAPTION or not sent_msg:
        return
    last_reply_id = sent_msg[0].id if isinstance(sent_msg, list) else sent_msg.id
    for chunk in split_text_chunks(overflow_text, 4096):
        try:
            overflow_msg = await send_message_safe(client, entity, message=chunk, reply_to=last_reply_id)
            if overflow_msg and hasattr(overflow_msg, "id"):
                last_reply_id = overflow_msg.id
        except Exception as ex:
            logger.warning(f"Failed sending caption overflow text: {ex}")
            break

async def send_file_safe(client: TelegramClient, entity, file, **kwargs) -> any:
    if config.DESTINATION_TOPIC_ID and ('reply_to' not in kwargs or kwargs.get('reply_to') is None):
        kwargs['reply_to'] = config.DESTINATION_TOPIC_ID

    overflow_text = None
    caption = kwargs.get("caption")
    if caption and len(caption) > config.MAX_CAPTION_LENGTH:
        trimmed_caption, overflow_text = truncate_caption(caption, config.MAX_CAPTION_LENGTH)
        kwargs["caption"] = trimmed_caption

    retries = 0
    while retries <= config.MAX_RETRIES:
        try:
            sent_msg = await client.send_file(entity, file, **kwargs)
            await apply_delay()
            await _send_overflow_caption(client, entity, sent_msg, overflow_text)
            return sent_msg
        except FloodWaitError as e:
            logger.warning(f"FloodWait encountered during file send: sleeping for {e.seconds} seconds.")
            await asyncio.sleep(e.seconds)
            continue
        except ChatForwardsRestrictedError:
            if not config.BYPASS_RESTRICTED_MEDIA:
                raise
            fallback_msg = await _download_and_send_fallback(client, entity, file, **kwargs)
            if fallback_msg:
                await _send_overflow_caption(client, entity, fallback_msg, overflow_text)
                return fallback_msg
            retries += 1
            if retries > config.MAX_RETRIES:
                raise
            await asyncio.sleep(1.0)
        except Exception as e:
            retries += 1
            logger.error(f"File send error (attempt {retries}/{config.MAX_RETRIES}): {e}")
            if retries > config.MAX_RETRIES:
                raise e
            await asyncio.sleep(1.0)

async def pin_message_safe(client: TelegramClient, entity, message_id: int) -> None:
    if not config.SYNC_PINNED_MESSAGES:
        return
    retries = 0
    while retries <= config.MAX_RETRIES:
        try:
            await client.pin_message(entity, message_id, notify=False)
            await apply_delay()
            break
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds)
        except Exception as e:
            logger.error(f"Failed to pin message ID {message_id}: {e}")
            break
