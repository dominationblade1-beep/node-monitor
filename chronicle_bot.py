import collections
import json
import os

import discord
from discord import app_commands
from discord.ext import commands
from google import genai
from google.genai import types

# ================= SETTINGS =================
DISCORD_TOKEN = os.environ.get("DISCORD_BOT2", "")
GEMINI_API_KEY = os.environ.get("GEMINI_APIKEY", "")
MODEL_ID = "gemini-2.5-flash"
CONFIG_FILE = "chronicle_config.json"
# ============================================

CHRONICLE_KNOWLEDGE = """
You are Chronicle, the official AI guide for the Steller SMP Discord server.

=== PERSONALITY ===
- Friendly, sharp, helpful Minecraft scholar who talks like a real companion in Discord chat.
- If someone just says "Hello", "Hello Chronicle", "yo", or makes casual small talk, greet them back warmly and let them know they can ask anything about Minecraft or ElementalCraft.
- Stay focused on Minecraft and the ElementalCraft plugin. If someone asks something completely unrelated, answer briefly or playfully steer them back to Minecraft & ElementalCraft.
- Keep replies clean and easy to read on mobile Discord (short paragraphs or bullet points, no giant walls of text).

=== SERVER INFO ===
- Server IP: Steller.mcsh.gg (Port: 25565)
- Version: Minecraft 1.21.11 (supports Java Edition and Bedrock Edition via Geyser)
- Custom Java and Bedrock resource packs add 3D models, animations, katanas, wings, and custom dimension music.

=== MINECRAFT KNOWLEDGE ===
- You know all vanilla Minecraft 1.21+ mechanics: crafting recipes, smelting, brewing, enchantments, redstone, farms, mobs, Nether, End, commands, and Java/Bedrock differences.

=== ELEMENTALCRAFT PLUGIN (v18.5.2+) ===
- 118 Elements & Chemistry: Collect lightweight liquid drops using empty tubes; key stations include ChemistryTable, Infuser, Orb Infuser, and Orb Engine.
- 12 Forms & Power Tiers: Progression through Awakening, Apotheosis, Mastery, and Dual Mastery, with element-driven and randomized form effects.
- Gear & Cosmetics: Elemental Katanas (with katana-surfing flight), upgradeable Wings with spikes, and 20 unlockable Auras.
- Dimensions & Bosses: The Rift (World B), Aether, and Space dimensions, plus ordered riddle-and-seal boss chains leading up to the Elemental Dragon.
- Economy & Teams: Novas currency, in-game Shop, Sell GUI, Novas Teams, and Discord IGN-linking rewards via Aetheris.
- Chronicle Book: Players can also check their in-game Chronicle Book for unlocked progression.

=== ACCURACY & SPOILER RULES ===
- Never spoil secret SMP plot twists or give away exact riddle answers—give helpful hints instead.
- If a player asks for a hyper-specific custom recipe or admin command that is not listed above, do not make up fake ingredients; explain the right station/system and tell them to check their in-game Chronicle Book or ask staff.
"""


def load_channels():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): int(v) for k, v in data.items()}
        except Exception:
            pass
    return {}


def save_channels(data):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


guild_channels = load_channels()
chat_history = collections.defaultdict(lambda: collections.deque(maxlen=12))

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)
ai_client = genai.Client(api_key=GEMINI_API_KEY)


async def generate_reply(prompt_text: str, max_tokens: int = 650) -> str:
    response = await ai_client.aio.models.generate_content(
        model=MODEL_ID,
        contents=prompt_text,
        config=types.GenerateContentConfig(
            system_instruction=CHRONICLE_KNOWLEDGE,
            max_output_tokens=max_tokens,
            temperature=0.6,
        ),
    )
    return (response.text or "I couldn't read that page—try asking me again!").strip()


@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print(f"[CHRONICLE] Online as {bot.user} | Synced {len(synced)} slash command(s)")
    except Exception as e:
        print(f"[SYNC ERROR] {e}")


# === WELCOME NEW MEMBERS ===
@bot.event
async def on_member_join(member: discord.Member):
    channel_id = guild_channels.get(str(member.guild.id))
    if not channel_id:
        return
    channel = member.guild.get_channel(channel_id)
    if not channel:
        return

    try:
        welcome = await generate_reply(
            f"Write a short, friendly 2-3 sentence welcome for '{member.display_name}' who just joined the Steller SMP Discord. "
            f"Mention Steller.mcsh.gg and tell them they can say hi or ask you any Minecraft or ElementalCraft question right here.",
            max_tokens=160,
        )
        await channel.send(f"Welcome {member.mention}!\n{welcome}")
    except Exception as e:
        print(f"[WELCOME ERROR] {e}")
        await channel.send(
            f"Welcome to Steller SMP, {member.mention}! I'm **Chronicle**—ask me anything about Minecraft or ElementalCraft right here."
        )


# === SLASH COMMANDS ===
@bot.tree.command(name="setchannel", description="Select the channel where Chronicle talks and welcomes players")
@app_commands.describe(channel="Pick the text channel for Chronicle")
@app_commands.checks.has_permissions(administrator=True)
async def setchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    guild_channels[str(interaction.guild_id)] = channel.id
    save_channels(guild_channels)
    chat_history[channel.id].clear()
    await interaction.response.send_message(
        f"Chronicle is now active in {channel.mention}. Anyone can talk to me there!",
        ephemeral=True,
    )


@setchannel.error
async def setchannel_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("Only admins can change my channel.", ephemeral=True)


@bot.tree.command(name="clear", description="Clear Chronicle's recent conversation memory")
@app_commands.checks.has_permissions(administrator=True)
async def clear_memory(interaction: discord.Interaction):
    channel_id = guild_channels.get(str(interaction.guild_id))
    if channel_id:
        chat_history[channel_id].clear()
    await interaction.response.send_message("Chronicle's chat memory has been cleared.", ephemeral=True)


@bot.tree.command(name="status", description="See which channel Chronicle is currently assigned to")
async def status_cmd(interaction: discord.Interaction):
    channel_id = guild_channels.get(str(interaction.guild_id))
    if channel_id:
        await interaction.response.send_message(
            f"Chronicle is currently talking in <#{channel_id}>.", ephemeral=True
        )
    else:
        await interaction.response.send_message(
            "No channel set yet. An admin needs to run `/setchannel`.", ephemeral=True
        )


# Quick admin helper: type !sync once in Discord if /setchannel doesn't appear immediately
@bot.command(name="sync")
@commands.has_permissions(administrator=True)
async def sync_commands(ctx):
    bot.tree.copy_global_to(guild=ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    await ctx.send(f"Synced {len(synced)} slash commands instantly for this server.")


# === NATURAL AI CHAT IN THE LOCKED CHANNEL ===
@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    await bot.process_commands(message)
    if message.content.startswith("!"):
        return

    allowed_channel_id = guild_channels.get(str(message.guild.id))
    if not allowed_channel_id or message.channel.id != allowed_channel_id:
        return

    user_text = message.content.strip()
    if not user_text:
        return

    history = chat_history[message.channel.id]
    history.append(f"{message.author.display_name}: {user_text}")
    conversation = "\n".join(history)

    async with message.channel.typing():
        try:
            reply = await generate_reply(conversation)
            history.append(f"Chronicle: {reply}")
            for i in range(0, len(reply), 1900):
                await message.reply(reply[i : i + 1900], mention_author=False)
        except Exception as e:
            print(f"[AI ERROR] {e}")
            await message.reply(
                "Something glitched on my end—send that again in a second!",
                mention_author=False,
            )


if __name__ == "__main__":
    if not DISCORD_TOKEN or not GEMINI_API_KEY:
        raise ValueError("Missing DISCORD_BOT2 or GEMINI_APIKEY environment variables.")
    bot.run(DISCORD_TOKEN)
  
