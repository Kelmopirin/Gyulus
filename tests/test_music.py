import unittest
from unittest.mock import patch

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
