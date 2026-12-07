import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.music import Music


class MusicCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_commands_register_without_conflict(self):
        async with commands.Bot(command_prefix="/", intents=discord.Intents.none()) as bot:
            with patch("cogs.music.Storage"):
                await bot.add_cog(Music(bot))

            self.assertIs(bot.get_command("enqueue"), bot.get_command("q"))
            self.assertIsNotNone(bot.get_command("q"))
            self.assertIsNotNone(bot.get_command("queue"))
            self.assertIsNotNone(bot.tree.get_command("q"))
            self.assertIsNotNone(bot.tree.get_command("queue"))
            self.assertIsNotNone(bot.get_command("next"))
            self.assertIsNotNone(bot.tree.get_command("next"))

    async def test_next_plays_first_queued_track_and_invalidates_old_callback(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.presigned_url = AsyncMock(return_value="https://example.com/song")
        voice = Mock()
        voice.guild.id = 1
        voice.is_connected.return_value = True
        voice.is_playing.return_value = True
        channel = SimpleNamespace(send=AsyncMock())
        ctx = SimpleNamespace(
            guild=voice.guild, voice_client=voice, channel=channel,
            send=AsyncMock(), defer=AsyncMock(),
        )
        state = music.player(1)
        state.token = 7
        state.queue = [("first", "First"), ("second", "Second")]

        with patch("cogs.music.discord.FFmpegPCMAudio"), patch("cogs.music.discord.PCMVolumeTransformer"):
            await Music.next.callback(music, ctx)

        self.assertEqual(state.queue, [("second", "Second")])
        self.assertEqual(state.track, "first")
        voice.stop.assert_called_once()
        voice.play.assert_called_once()
        channel.send.assert_awaited_once_with("Lejátszás: **First**")
        await music._on_playback_finished(voice, 7)
        self.assertEqual(state.queue, [("second", "Second")])

    async def test_next_with_empty_queue_keeps_current_track(self):
        with patch("cogs.music.Storage"):
            music = Music(None)
        voice = Mock()
        voice.is_connected.return_value = True
        ctx = SimpleNamespace(
            guild=SimpleNamespace(id=1), voice_client=voice,
            send=AsyncMock(), defer=AsyncMock(),
        )
        await Music.next.callback(music, ctx)
        ctx.send.assert_awaited_once_with("A lejátszási sor üres.")
        voice.stop.assert_not_called()
        voice.play.assert_not_called()

    async def test_next_requires_voice_connection(self):
        with patch("cogs.music.Storage"):
            music = Music(None)
        ctx = SimpleNamespace(voice_client=None, send=AsyncMock())
        await Music.next.callback(music, ctx)
        ctx.send.assert_awaited_once_with("A bot nincs hangcsatornában.")
