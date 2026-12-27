import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.music import DownloadError, EG_BEFORE_OPTIONS, Music


class MusicCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_download_uploads_track_and_cleans_up_temporary_directory(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)

        async def download(url, directory):
            track = directory / "track.mp3"
            track.write_bytes(b"audio")
            return track, "Title"

        async def upload(track, key):
            self.assertEqual(track.read_bytes(), b"audio")
            self.assertEqual(key, "song")

        storage.return_value.upload = AsyncMock(side_effect=upload)
        with patch("cogs.music.download_mp3", side_effect=download) as downloader:
            self.assertEqual(await music._request_download("https://example.com", "song"), "Title")

        downloader.assert_awaited_once()
        track = storage.return_value.upload.await_args.args[0]
        self.assertIsInstance(track, Path)
        self.assertFalse(track.parent.exists())

    async def test_download_errors_are_reported_without_upload(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.upload = AsyncMock()
        with patch("cogs.music.download_mp3", side_effect=DownloadError("Letöltési hiba")):
            with self.assertRaisesRegex(DownloadError, "Letöltési hiba"):
                await music._request_download("https://example.com", "song")
        storage.return_value.upload.assert_not_awaited()

    async def test_upload_error_is_reported_and_temporary_directory_is_cleaned(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.upload = AsyncMock(side_effect=OSError("upload failed"))
        with patch("cogs.music.download_mp3") as downloader:
            async def download(url, directory):
                return directory / "track.mp3", None

            downloader.side_effect = download
            with self.assertRaisesRegex(DownloadError, "A feltöltés a zenetárba nem sikerült"):
                await music._request_download("https://example.com", "song")
        track = storage.return_value.upload.await_args.args[0]
        self.assertFalse(track.parent.exists())

    async def test_downloads_are_processed_one_at_a_time(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.upload = AsyncMock()
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        started = []

        async def download(url, directory):
            started.append(url)
            if url == "first":
                first_started.set()
                await release_first.wait()
            return directory / "track.mp3", url

        with patch("cogs.music.download_mp3", side_effect=download):
            first = asyncio.create_task(music._request_download("first", "first"))
            await first_started.wait()
            second = asyncio.create_task(music._request_download("second", "second"))
            await asyncio.sleep(0)
            self.assertEqual(started, ["first"])
            release_first.set()
            self.assertEqual(await asyncio.gather(first, second), ["first", "second"])

    async def test_cached_temporary_track_is_not_downloaded_again(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.exists = AsyncMock(return_value=True)
        with patch("cogs.music.download_mp3") as downloader:
            key, title = await music._prepare_temp_track("https://example.com")
        self.assertTrue(key.startswith("temp/"))
        self.assertEqual(title, "https://example.com")
        downloader.assert_not_awaited()

    async def test_uncached_temporary_track_uses_downloaded_title(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.exists = AsyncMock(return_value=False)
        music._request_download = AsyncMock(return_value="Downloaded title")
        key, title = await music._prepare_temp_track("ytsearch1:example")
        music._request_download.assert_awaited_once_with("ytsearch1:example", key)
        self.assertTrue(key.startswith("temp/"))
        self.assertEqual(title, "Downloaded title")

    async def test_download_command_reports_download_failure(self):
        with patch("cogs.music.Storage"):
            music = Music(None)
        music._request_download = AsyncMock(side_effect=DownloadError("Letöltési hiba"))
        ctx = SimpleNamespace(defer=AsyncMock(), send=AsyncMock())
        await Music.download.callback(music, ctx, query="https://example.com My Song")
        music._request_download.assert_awaited_once_with("https://example.com", "my song")
        ctx.send.assert_awaited_once_with("Letöltési hiba")

    async def test_tracks_finish_and_queued_tracks_play_in_order_with_loop_enabled(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.presigned_url = AsyncMock(return_value="https://example.com/song")
        voice = Mock()
        voice.guild.id = 1
        voice.is_connected.return_value = True
        voice.is_playing.return_value = False
        voice.is_paused.return_value = False
        channel = SimpleNamespace(send=AsyncMock())
        state = music.player(1)
        state.queue = [("first", "First"), ("second", "Second")]

        with patch("cogs.music.discord.FFmpegPCMAudio") as ffmpeg, patch(
            "cogs.music.discord.PCMVolumeTransformer"
        ):
            await music._start_track(voice, channel, "current", "Current")
            self.assertEqual(ffmpeg.call_args.kwargs["before_options"], EG_BEFORE_OPTIONS)
            await music._on_playback_finished(voice, state.token)
            self.assertEqual(state.track, "first")
            self.assertEqual(state.queue, [("second", "Second")])
            await music._on_playback_finished(voice, state.token)
            self.assertEqual(state.track, "second")
            self.assertEqual(state.queue, [])

        self.assertEqual(
            [call.args[0] for call in channel.send.await_args_list],
            ["Lejátszás: **Current**", "Lejátszás: **First**", "Lejátszás: **Second**"],
        )

    async def test_empty_queue_preserves_loop_and_random_fallback(self):
        with patch("cogs.music.Storage") as storage:
            music = Music(None)
        storage.return_value.list_tracks = AsyncMock(return_value=["current", "other"])
        voice = Mock()
        voice.guild.id = 1
        voice.is_connected.return_value = True
        state = music.player(1)
        state.track = "current"
        state.text_channel = channel = SimpleNamespace(send=AsyncMock())
        music._start_track = AsyncMock()

        await music._on_playback_finished(voice, state.token)
        music._start_track.assert_awaited_once_with(voice, channel, "current", "current")
        music._start_track.reset_mock()
        state.loop = False
        await music._on_playback_finished(voice, state.token)
        music._start_track.assert_awaited_once_with(voice, channel, "other", "other")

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


class AloneDisconnectTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch("cogs.music.Storage"):
            self.music = Music(None)
        self.addAsyncCleanup(self.music.cog_unload)
        self.guild = SimpleNamespace(id=1)
        self.bot_member = SimpleNamespace(id=10, guild=self.guild)
        self.channel = Mock()
        self.channel.id = 100
        self.channel.members = [self.bot_member]
        self.bot_member.voice = SimpleNamespace(channel=self.channel)
        self.guild.me = self.bot_member
        self.guild.voice_client = SimpleNamespace(disconnect=AsyncMock())
        self.other = SimpleNamespace(id=20, guild=self.guild)

    async def test_disconnects_after_five_minutes_alone(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            self.assertEqual(delay, 300)
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep) as sleeper:
            await self.music.on_voice_state_update(
                self.other, SimpleNamespace(channel=self.channel), SimpleNamespace(channel=None)
            )
            task = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            self.guild.voice_client.disconnect.assert_not_awaited()
            finish.set()
            await task

        sleeper.assert_awaited_once_with(300)
        self.guild.voice_client.disconnect.assert_awaited_once()
        self.assertEqual(self.music.player(self.guild.id).token, 1)
        self.assertNotIn(self.guild.id, self.music.alone_tasks)

    async def test_join_cancels_timer_and_departure_starts_a_new_one(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            first = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            self.channel.members.append(self.other)
            await self.music.on_voice_state_update(
                self.other, SimpleNamespace(channel=None), SimpleNamespace(channel=self.channel)
            )
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            self.assertNotIn(self.guild.id, self.music.alone_tasks)

            self.channel.members.remove(self.other)
            await self.music.on_voice_state_update(
                self.other, SimpleNamespace(channel=self.channel), SimpleNamespace(channel=None)
            )
            second = self.music.alone_tasks[self.guild.id][1]
            self.assertIsNot(first, second)
            finish.set()
            await second

        self.guild.voice_client.disconnect.assert_awaited_once()

    async def test_other_voice_events_do_not_restart_timer(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            task = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            other_channel = Mock()
            await self.music.on_voice_state_update(
                self.other, SimpleNamespace(channel=None), SimpleNamespace(channel=other_channel)
            )
            self.assertIs(self.music.alone_tasks[self.guild.id][1], task)
            await self.music.on_voice_state_update(
                self.bot_member, SimpleNamespace(channel=self.channel), SimpleNamespace(channel=self.channel)
            )
            self.assertIs(self.music.alone_tasks[self.guild.id][1], task)
            finish.set()
            await task

    async def test_rechecks_members_before_disconnecting(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            task = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            self.channel.members.append(self.other)
            finish.set()
            await task

        self.guild.voice_client.disconnect.assert_not_awaited()
        self.assertNotIn(self.guild.id, self.music.alone_tasks)

    async def test_moving_bot_to_another_channel_restarts_timer(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            first = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            next_channel = Mock()
            next_channel.id = 101
            next_channel.members = [self.bot_member]
            self.bot_member.voice.channel = next_channel
            await self.music.on_voice_state_update(
                self.bot_member, SimpleNamespace(channel=self.channel), SimpleNamespace(channel=next_channel)
            )
            second = self.music.alone_tasks[self.guild.id][1]
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            self.assertIsNot(first, second)
            finish.set()
            await second
        self.guild.voice_client.disconnect.assert_awaited_once()

    async def test_brief_join_restarts_timer_even_if_member_already_left(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            first = self.music.alone_tasks[self.guild.id][1]
            await started.wait()
            await self.music.on_voice_state_update(
                self.other, SimpleNamespace(channel=None), SimpleNamespace(channel=self.channel)
            )
            second = self.music.alone_tasks[self.guild.id][1]
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            self.assertIsNot(first, second)
            finish.set()
            await second

    async def test_timers_are_independent_and_cancelled_when_cog_unloads(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def sleep(delay):
            started.set()
            await finish.wait()

        other_guild = SimpleNamespace(id=2)
        other_bot = SimpleNamespace(id=10, guild=other_guild)
        other_channel = Mock()
        other_channel.id = 200
        other_channel.members = [other_bot]
        other_bot.voice = SimpleNamespace(channel=other_channel)
        other_guild.me = other_bot
        other_guild.voice_client = SimpleNamespace(disconnect=AsyncMock())

        with patch("cogs.music.asyncio.sleep", side_effect=sleep):
            self.music._update_alone_timer(self.guild)
            first = self.music.alone_tasks[self.guild.id][1]
            self.music._update_alone_timer(other_guild)
            second = self.music.alone_tasks[other_guild.id][1]
            await started.wait()
            self.bot_member.voice = None
            await self.music.on_voice_state_update(
                self.bot_member, SimpleNamespace(channel=self.channel), SimpleNamespace(channel=None)
            )
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            self.assertIs(self.music.alone_tasks[other_guild.id][1], second)
            await self.music.cog_unload()
            self.assertTrue(second.cancelled())
            self.assertEqual(self.music.alone_tasks, {})
