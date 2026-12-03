import os
import io
import sqlite3
import traceback
import asyncio
import getpass
import copy
import uuid
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont
import emoji as emoji_lib

# ============================================================
# EMIRATI BOT - WELCOME + TICKETS
# Set DISCORD_TOKEN in CMD. Never paste your token into this file.
# ============================================================

def prompt_for_token():
    """Prompt securely on every launch; token input is hidden and never saved."""
    print("====================================")
    print("          EMIRATI BOT STARTUP")
    print("====================================")
    try:
        token = getpass.getpass("Enter your Discord bot token (input hidden): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nStartup cancelled.")
        raise SystemExit(1)
    if not token:
        raise SystemExit("No token entered. Close this window and run python h.py again.")
    return token


TOKEN = os.getenv("DISCORD_TOKEN", "").strip() or prompt_for_token()

BURGUNDY = 0x4A0008
CREAM = (255, 246, 232)

# Persistent local database: setup and ticket records survive restarts.
DB_PATH = os.getenv("EMIRATI_DB_PATH", "emirati_bot.db")
db = sqlite3.connect(DB_PATH)
db.execute("PRAGMA foreign_keys = ON")
db.execute("""
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER PRIMARY KEY,
    welcome_channel INTEGER,
    leave_channel INTEGER,
    ticket_panel_channel INTEGER,
    ticket_staff_role INTEGER,
    ticket_log_channel INTEGER,
    ticket_category INTEGER,
    streak_channel INTEGER
)
""")
db.execute("""
CREATE TABLE IF NOT EXISTS welcome_counts (
    guild_id INTEGER PRIMARY KEY,
    join_count INTEGER NOT NULL DEFAULT 0
)
""")
db.execute("""
CREATE TABLE IF NOT EXISTS tickets (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    ticket_type TEXT NOT NULL,
    claimed_by INTEGER
)
""")
# Safe schema migration for databases created by earlier Emirati Bot versions.
columns = {row[1] for row in db.execute("PRAGMA table_info(guild_settings)").fetchall()}
if "streak_channel" not in columns:
    db.execute("ALTER TABLE guild_settings ADD COLUMN streak_channel INTEGER")
db.execute("""
CREATE TABLE IF NOT EXISTS user_streaks (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    streak_count INTEGER NOT NULL DEFAULT 0,
    last_streak_date TEXT,
    PRIMARY KEY (guild_id, user_id)
)
""")
db.commit()


def get_guild_settings(guild_id):
    row = db.execute(
        "SELECT welcome_channel, leave_channel, ticket_panel_channel, "
        "ticket_staff_role, ticket_log_channel, ticket_category, streak_channel "
        "FROM guild_settings WHERE guild_id = ?",
        (guild_id,)
    ).fetchone()
    if not row:
        return {}
    keys = (
        "welcome_channel", "leave_channel", "ticket_panel_channel",
        "ticket_staff_role", "ticket_log_channel", "ticket_category", "streak_channel"
    )
    return dict(zip(keys, row))


def update_guild_settings(guild_id, **values):
    current = get_guild_settings(guild_id)
    current.update(values)
    db.execute(
        """INSERT INTO guild_settings
           (guild_id, welcome_channel, leave_channel, ticket_panel_channel,
            ticket_staff_role, ticket_log_channel, ticket_category, streak_channel)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(guild_id) DO UPDATE SET
             welcome_channel=excluded.welcome_channel,
             leave_channel=excluded.leave_channel,
             ticket_panel_channel=excluded.ticket_panel_channel,
             ticket_staff_role=excluded.ticket_staff_role,
             ticket_log_channel=excluded.ticket_log_channel,
             ticket_category=excluded.ticket_category,
             streak_channel=excluded.streak_channel""",
        (guild_id, current.get("welcome_channel"), current.get("leave_channel"),
         current.get("ticket_panel_channel"), current.get("ticket_staff_role"),
         current.get("ticket_log_channel"), current.get("ticket_category"),
         current.get("streak_channel"))
    )
    db.commit()


def get_ticket(channel_id):
    return db.execute(
        "SELECT guild_id, owner_id, ticket_type, claimed_by "
        "FROM tickets WHERE channel_id = ?", (channel_id,)
    ).fetchone()


def is_staff(member, role_id):
    return member.guild_permissions.administrator or any(
        role.id == role_id for role in getattr(member, "roles", [])
    )


def make_embed(title, description):
    return discord.Embed(title=title, description=description, color=BURGUNDY)


# -------------------- BOT + INTENTS --------------------
intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.voice_states = True

# Optional extra accounts that may use commands even without Administrator.
# You can leave these example IDs unchanged; Administrator permission and the
# server owner are checked automatically below.
FOUNDER_IDS = {
    350055089899044865,  # OPTIONAL: YOUR_DISCORD_USER_ID
    214586325020573696,  # OPTIONAL: SERVER_FOUNDER_USER_ID
}


class FounderOnlyCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        is_server_owner = guild is not None and interaction.user.id == guild.owner_id
        has_administrator = (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        )
        is_extra_founder = interaction.user.id in FOUNDER_IDS

        if is_server_owner or has_administrator or is_extra_founder:
            return True

        message = (
            "₊˚⊹ This bot is private. You need the **Administrator** permission "
            "to use its commands. ⊹˚₊"
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
        return False


class EmiratiBot(commands.Bot):
    async def setup_hook(self):
        # Persistent views keep ticket buttons working after a restart.
        self.add_view(TicketPanel())
        self.add_view(TicketControls())
        # Slash commands are synced once per server in on_ready.


bot = EmiratiBot(command_prefix="!", intents=intents, tree_cls=FounderOnlyCommandTree)


# ============================================================
# WELCOME SYSTEM
# ============================================================

def get_font(size, bold=False):
    candidates = []
    if os.name == "nt":
        candidates += [
            r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\georgiab.ttf" if bold else r"C:\Windows\Fonts\georgia.ttf",
        ]
    candidates.append(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


async def create_banner(member, count):
    width, height = 1200, 500
    image = Image.new("RGB", (width, height), (25, 3, 8))
    draw = ImageDraw.Draw(image)

    for y in range(height):
        shade = int(18 + 18 * (1 - abs(y - height / 2) / (height / 2)))
        draw.line((0, y, width, y), fill=(shade + 14, 2, 7))

    draw.rounded_rectangle((16, 16, width - 16, height - 16), radius=32,
                           outline=(180, 105, 105), width=4)
    draw.rounded_rectangle((29, 29, width - 29, height - 29), radius=25,
                           outline=(105, 29, 39), width=2)

    avatar_data = await member.display_avatar.with_size(256).read()
    avatar = Image.open(io.BytesIO(avatar_data)).convert("RGBA").resize((260, 260))
    mask = Image.new("L", (260, 260), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 259, 259), fill=255)
    draw.ellipse((54, 94, 334, 374), fill=(20, 3, 7), outline=CREAM, width=8)
    image.paste(avatar, (64, 104), mask)

    draw = ImageDraw.Draw(image)
    draw.text((380, 72), "EMIRATI", font=get_font(28, True), fill=(218, 180, 165))
    draw.line((380, 116, 1125, 116), fill=(135, 54, 65), width=2)
    draw.text((380, 150), "WELCOME TO", font=get_font(40, True), fill=CREAM)
    draw.text((380, 202), "EMIRATI", font=get_font(82, True), fill=CREAM)
    draw.text((386, 315), member.display_name[:24],
              font=get_font(36, True), fill=(235, 207, 192))
    draw.text((386, 375), f"MEMBER  #{count}",
              font=get_font(26, True), fill=(205, 155, 155))
    draw.text((820, 435), "WELCOME TO THE COMMUNITY",
              font=get_font(17, True), fill=(205, 155, 155))

    output = io.BytesIO()
    image.save(output, "PNG")
    output.seek(0)
    return discord.File(output, filename="emirati-welcome.png")


async def send_welcome(member, channel, count):
    banner = await create_banner(member, count)
    embed = discord.Embed(
        description=(
            "₊˚⊹ **welcome to emirati** ⊹˚₊\n\n"
            f"✦ Welcome, {member.mention}!\n"
            f"✦ You're our **#{count}** member.\n"
            "✦ Make yourself at home!\n\n"
            "We're glad to have you here. ♡"
        ),
        color=BURGUNDY
    )
    embed.set_image(url="attachment://emirati-welcome.png")
    await channel.send(content=member.mention, embed=embed, file=banner)


@bot.event
async def on_member_join(member):
    # This event requires Server Members Intent to be enabled both here
    # and in Discord Developer Portal > Bot > Privileged Gateway Intents.
    print(f"JOIN EVENT RECEIVED: {member} ({member.id}) in {member.guild.name}")
    config = get_guild_settings(member.guild.id)
    channel_id = config.get("welcome_channel")
    if not channel_id:
        print(f"WELCOME NOT SENT: run /welcome-setup in {member.guild.name} first.")
        return

    channel = member.guild.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.NotFound:
            print("WELCOME ERROR: saved welcome channel was deleted. Run /welcome-setup again.")
            return
        except discord.Forbidden:
            print("WELCOME ERROR: bot cannot access the saved welcome channel.")
            return
        except discord.HTTPException:
            print("WELCOME ERROR: Discord could not return the saved welcome channel.")
            traceback.print_exc()
            return

    if not isinstance(channel, discord.TextChannel):
        print("WELCOME ERROR: configured welcome destination is not a text channel.")
        return

    row = db.execute(
        "SELECT join_count FROM welcome_counts WHERE guild_id = ?",
        (member.guild.id,)
    ).fetchone()
    count = (row[0] if row else 0) + 1
    db.execute(
        "INSERT INTO welcome_counts(guild_id, join_count) VALUES (?, ?) "
        "ON CONFLICT(guild_id) DO UPDATE SET join_count=excluded.join_count",
        (member.guild.id, count)
    )
    db.commit()

    try:
        await send_welcome(member, channel, count)
        print(f"WELCOME SENT: {member} - member #{count} in #{channel.name}")
    except discord.Forbidden:
        print("WELCOME ERROR: missing View Channel, Send Messages, Embed Links, or Attach Files permission.")
        traceback.print_exc()
    except Exception:
        print("WELCOME SEND FAILED:")
        traceback.print_exc()


@bot.event
async def on_member_remove(member):
    config = get_guild_settings(member.guild.id)
    channel_id = config.get("leave_channel")
    if not channel_id:
        return
    channel = member.guild.get_channel(channel_id)
    if channel is None:
        print("LEAVE LOG ERROR: configured leave channel no longer exists.")
        return
    try:
        remaining = member.guild.member_count
        embed = discord.Embed(
            title="₊˚⊹ member left ⊹˚₊",
            description=(
                f"✦ **{discord.utils.escape_markdown(member.display_name)}** has left Emirati.\n"
                f"✦ Members remaining: **{remaining if remaining is not None else 'Unknown'}**\n\n"
                "We wish you the best! ♡"
            ),
            color=BURGUNDY
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="User ID", value=str(member.id), inline=True)
        await channel.send(embed=embed)
        print(f"LEAVE LOG SENT: {member}")
    except Exception:
        print("LEAVE LOG FAILED:")
        traceback.print_exc()


@bot.tree.command(name="welcome-setup", description="Set the welcome and leave-log channels")
@app_commands.describe(
    welcome_channel="Channel for new-member welcome banners",
    leave_channel="Channel for member departure logs"
)
async def welcome_setup(interaction: discord.Interaction,
                        welcome_channel: discord.TextChannel,
                        leave_channel: discord.TextChannel):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside your server.", ephemeral=True)
    me = interaction.guild.me
    for channel, label, needs_files in (
        (welcome_channel, "welcome", True), (leave_channel, "leave-log", False)
    ):
        perms = channel.permissions_for(me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await interaction.response.send_message(
                f"I need View Channel, Send Messages, and Embed Links in {label} channel.",
                ephemeral=True
            )
        if needs_files and not perms.attach_files:
            return await interaction.response.send_message(
                f"I also need Attach Files in {welcome_channel.mention}.", ephemeral=True
            )

    update_guild_settings(
        interaction.guild.id,
        welcome_channel=welcome_channel.id,
        leave_channel=leave_channel.id
    )
    # First join after the initial welcome setup starts at #1.
    db.execute(
        "INSERT INTO welcome_counts(guild_id, join_count) VALUES (?, 0) "
        "ON CONFLICT(guild_id) DO UPDATE SET join_count=0",
        (interaction.guild.id,)
    )
    db.commit()

    await interaction.response.send_message(
        "**Emirati Welcome setup saved!**\n"
        f"Welcome channel: {welcome_channel.mention}\n"
        f"Leave-log channel: {leave_channel.mention}\n"
        "The next new member will be **#1**.\n"
        "Use `/welcome-test` to preview the banner.",
        ephemeral=True
    )


@bot.tree.command(name="welcome-test", description="Preview the Emirati welcome banner")
async def welcome_test(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside your server.", ephemeral=True)
    config = get_guild_settings(interaction.guild.id)
    channel_id = config.get("welcome_channel")
    channel = interaction.guild.get_channel(channel_id) if channel_id else None
    if channel is None:
        return await interaction.response.send_message("Run `/welcome-setup` first.", ephemeral=True)

    row = db.execute("SELECT join_count FROM welcome_counts WHERE guild_id = ?",
                     (interaction.guild.id,)).fetchone()
    preview_count = (row[0] if row else 0) + 1
    await interaction.response.defer(ephemeral=True)
    try:
        await send_welcome(interaction.user, channel, preview_count)
        await interaction.followup.send(f"Test welcome sent in {channel.mention}.", ephemeral=True)
    except Exception:
        traceback.print_exc()
        await interaction.followup.send("Test failed. Check CMD for details.", ephemeral=True)


@bot.tree.command(name="welcome-status", description="Check the Emirati welcome system configuration")
async def welcome_status(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside your server.", ephemeral=True)
    config = get_guild_settings(interaction.guild.id)
    welcome_id = config.get("welcome_channel")
    leave_id = config.get("leave_channel")
    welcome_channel = interaction.guild.get_channel(welcome_id) if welcome_id else None
    leave_channel = interaction.guild.get_channel(leave_id) if leave_id else None
    row = db.execute("SELECT join_count FROM welcome_counts WHERE guild_id = ?",
                     (interaction.guild.id,)).fetchone()
    count = row[0] if row else 0
    embed = discord.Embed(title="Emirati Welcome Status", color=BURGUNDY)
    embed.add_field(name="Welcome channel", value=welcome_channel.mention if welcome_channel else "Not configured / inaccessible", inline=False)
    embed.add_field(name="Leave-log channel", value=leave_channel.mention if leave_channel else "Not configured / inaccessible", inline=False)
    embed.add_field(name="Join count", value=str(count), inline=True)
    embed.add_field(name="Members intent in code", value="Enabled" if bot.intents.members else "Disabled", inline=True)
    embed.add_field(name="Portal setting", value="Make sure Server Members Intent is enabled in Developer Portal → Bot → Privileged Gateway Intents.", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ============================================================
# ADMIN /SAY COMMAND
# ============================================================
class SayChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, message_text: str):
        super().__init__(
            placeholder="Choose the channel to send the message to...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
            custom_id=f"emirati_say_channel_{uuid.uuid4().hex[:12]}"
        )
        self.message_text = message_text

    async def callback(self, interaction: discord.Interaction):
        # Acknowledge the component interaction immediately. Sending a message
        # or fetching a channel can take longer than Discord's 3-second limit.
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            guild = interaction.guild
            if guild is None:
                return await interaction.followup.send(
                    "Use this command inside your server.", ephemeral=True
                )

            selected = self.values[0]
            selected_id = getattr(selected, "id", None)
            if selected_id is None:
                return await interaction.followup.send(
                    "I couldn't identify that channel. Please run `/say` again.",
                    ephemeral=True
                )

            # ChannelSelect values can be resolved channel objects or partial
            # app-command channel objects. Resolve them to a real guild channel.
            channel = guild.get_channel(int(selected_id))
            if channel is None:
                try:
                    channel = await bot.fetch_channel(int(selected_id))
                except (discord.NotFound, discord.Forbidden):
                    channel = None

            if not isinstance(channel, discord.TextChannel):
                return await interaction.followup.send(
                    "Please choose a text or announcement channel.", ephemeral=True
                )

            bot_member = guild.me
            if bot_member is None and bot.user is not None:
                bot_member = guild.get_member(bot.user.id)
            if bot_member is None:
                return await interaction.followup.send(
                    "I couldn't verify the bot's server permissions. Please try again.",
                    ephemeral=True
                )

            permissions = channel.permissions_for(bot_member)
            if not (permissions.view_channel and permissions.send_messages):
                return await interaction.followup.send(
                    f"I cannot send messages in {channel.mention}. Give me View Channel "
                    "and Send Messages permissions there.",
                    ephemeral=True
                )

            message = self.message_text.strip()
            if not message:
                return await interaction.followup.send(
                    "Your message was empty. Please run `/say` again.", ephemeral=True
                )

            await channel.send(
                content=message,
                # Keep @everyone, @here, role and user mentions from pinging people.
                allowed_mentions=discord.AllowedMentions.none()
            )
            # Finish the deferred interaction itself so Discord does not leave
            # a thinking indicator or report that the bot failed to respond.
            if self.view is not None:
                for item in self.view.children:
                    item.disabled = True
                # Disable the channel picker that the administrator clicked.
                if interaction.message is not None:
                    try:
                        await interaction.message.edit(view=self.view)
                    except discord.HTTPException:
                        pass
                self.view.stop()
            await interaction.edit_original_response(
                content=f"✅ Your message was sent to {channel.mention}.",
                view=None
            )

        except discord.Forbidden:
            await interaction.edit_original_response(
                content="Discord denied permission to send in that channel. Check my permissions.",
                view=None
            )
        except discord.HTTPException:
            traceback.print_exc()
            await interaction.edit_original_response(
                content="Discord couldn't send the message. Please try again.",
                view=None
            )
        except Exception:
            traceback.print_exc()
            await interaction.edit_original_response(
                content="Something went wrong while sending the message. Check the CMD window.",
                view=None
            )


class SayChannelView(discord.ui.View):
    def __init__(self, message_text: str, requester_id: int):
        super().__init__(timeout=180)
        self.requester_id = requester_id
        self._say_message = None
        self.add_item(SayChannelSelect(message_text))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the administrator who started `/say` can use this menu.",
                ephemeral=True
            )
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self._say_message is not None:
            try:
                await self._say_message.edit(view=self)
            except discord.HTTPException:
                pass


class SayMessageModal(discord.ui.Modal, title="Send a message as Emirati Bot"):
    message_text = discord.ui.TextInput(
        label="What should the bot say?",
        style=discord.TextStyle.paragraph,
        placeholder="Write your message here...",
        min_length=1,
        max_length=2000,
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message(
                "Use this command inside your server.", ephemeral=True
            )
        text = str(self.message_text).strip()
        if not text:
            return await interaction.response.send_message(
                "Please enter a message before continuing.", ephemeral=True
            )
        view = SayChannelView(text, interaction.user.id)
        await interaction.response.send_message(
            "**Where should I send this message?** Choose a channel below.",
            view=view,
            ephemeral=True
        )
        try:
            view._say_message = await interaction.original_response()
        except discord.HTTPException:
            traceback.print_exc()


@bot.tree.command(name="say", description="Send a message through Emirati Bot")
async def say_command(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message(
            "Use this command inside your server.", ephemeral=True
        )
    await interaction.response.send_modal(SayMessageModal())


# ============================================================
# VOICE COMMANDS + DAILY MESSAGE STREAKS
# ============================================================
DUBAI_TZ = ZoneInfo("Asia/Dubai")


def get_message_preview_url(message: discord.Message):
    """Return a safe preview URL for an image or sticker in the message."""
    for attachment in message.attachments:
        content_type = (attachment.content_type or "").lower()
        filename = attachment.filename.lower()
        if content_type.startswith("image/") or filename.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            return attachment.url

    for sticker in message.stickers:
        # Lottie stickers are JSON animations and cannot be displayed as an embed image.
        sticker_format = str(getattr(sticker, "format", "")).lower()
        if "lottie" not in sticker_format:
            return str(sticker.url)
    return None


@bot.tree.command(name="joinvc", description="Join the voice channel you are currently in")
async def joinvc_command(interaction: discord.Interaction):
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
    voice_state = interaction.user.voice
    if voice_state is None or voice_state.channel is None:
        return await interaction.response.send_message("Join a voice channel first, then run `/joinvc`.", ephemeral=True)
    channel = voice_state.channel
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        existing = interaction.guild.voice_client
        if existing and existing.is_connected():
            if existing.channel.id == channel.id:
                return await interaction.followup.send(f"I'm already in {channel.mention}.", ephemeral=True)
            await existing.move_to(channel)
        else:
            await channel.connect()
        await interaction.followup.send(f"🔊 Joined {channel.mention}.", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("I need Connect and Speak permissions in that voice channel.", ephemeral=True)
    except Exception:
        traceback.print_exc()
        await interaction.followup.send("I couldn't join that voice channel. Check the bot permissions and hosting logs.", ephemeral=True)


@bot.tree.command(name="leave", description="Leave the voice channel")
async def leave_command(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
    voice_client = interaction.guild.voice_client
    if voice_client is None or not voice_client.is_connected():
        return await interaction.response.send_message("I'm not connected to a voice channel.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await voice_client.disconnect(force=True)
    await interaction.followup.send("👋 I left the voice channel.", ephemeral=True)


@bot.tree.command(name="streak-setup", description="Choose the channel where daily activity streaks are counted")
@app_commands.describe(channel="Any message, sticker, image, GIF, or emoji in this channel counts")
async def streak_setup(interaction: discord.Interaction, channel: discord.TextChannel):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside your server.", ephemeral=True)
    perms = channel.permissions_for(interaction.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await interaction.response.send_message("I need View Channel, Send Messages, and Embed Links there.", ephemeral=True)
    update_guild_settings(interaction.guild.id, streak_channel=channel.id)
    await interaction.response.send_message(
        f"✅ Daily activity streaks are now active in {channel.mention}. Any message from a member counts — text, emoji, sticker, image, GIF, or attachment. Each member earns one increase per Dubai calendar day.",
        ephemeral=True
    )


@bot.event
async def on_message(message: discord.Message):
    # Every member message in the configured streak channel qualifies. This includes
    # text, Unicode/custom emoji, stickers, images, GIFs, and file attachments.
    if message.guild is None or message.author.bot or message.webhook_id is not None:
        return
    config = get_guild_settings(message.guild.id)
    if config.get("streak_channel") != message.channel.id:
        return

    today = datetime.now(DUBAI_TZ).date()
    today_text = today.isoformat()
    row = db.execute(
        "SELECT streak_count, last_streak_date FROM user_streaks WHERE guild_id = ? AND user_id = ?",
        (message.guild.id, message.author.id)
    ).fetchone()

    if row and row[1] == today_text:
        return  # One increase per member per day; avoid duplicate cards.

    if row and row[1]:
        try:
            previous_day = datetime.fromisoformat(row[1]).date()
        except ValueError:
            previous_day = today - timedelta(days=2)
        new_count = row[0] + 1 if previous_day == today - timedelta(days=1) else 1
    else:
        new_count = 1

    db.execute(
        "INSERT INTO user_streaks(guild_id, user_id, streak_count, last_streak_date) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(guild_id, user_id) DO UPDATE SET streak_count=excluded.streak_count, last_streak_date=excluded.last_streak_date",
        (message.guild.id, message.author.id, new_count, today_text)
    )
    db.commit()

    # Polished Emirati burgundy + cream streak card.
    embed = discord.Embed(
        title="✦  DAILY STREAK UPDATED  ✦",
        description=(
            f"**{message.author.display_name}**\n"
            f"{message.author.mention}\n\n"
            f"🔥  **{new_count:,} DAY{'S' if new_count != 1 else ''}**\n"
            "Your daily activity has been recorded."
        ),
        color=BURGUNDY,
        timestamp=datetime.now(DUBAI_TZ)
    )
    embed.set_author(name="EMIRATI • STREAK CLUB", icon_url=message.guild.icon.url if message.guild.icon else None)
    embed.set_thumbnail(url=message.author.display_avatar.url)

    preview_url = get_message_preview_url(message)
    if preview_url:
        embed.set_image(url=preview_url)

    next_milestone = ((new_count // 7) + 1) * 7
    remaining = next_milestone - new_count
    embed.add_field(name="NEXT MILESTONE", value=f"**{next_milestone} days**  ·  {remaining} to go", inline=True)
    embed.add_field(name="DAILY CHECK-IN", value="✅ Recorded", inline=True)
    embed.set_footer(text="ONE CHECK-IN PER DAY  •  DUBAI TIME")
    try:
        await message.channel.send(embed=embed)
    except discord.Forbidden:
        print(f"STREAK ERROR: Missing send/embed permission in channel {message.channel.id}")
    except discord.HTTPException:
        traceback.print_exc()


# ============================================================
# TICKET SYSTEM
# ============================================================
class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def create_ticket(self, interaction, ticket_type):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        if guild is None:
            return await interaction.followup.send("This button only works in a server.", ephemeral=True)

        config = get_guild_settings(guild.id)
        category_id = config.get("ticket_category")
        staff_role_id = config.get("ticket_staff_role")
        category = guild.get_channel(category_id) if category_id else None
        staff_role = guild.get_role(staff_role_id) if staff_role_id else None
        if category is None or staff_role is None:
            return await interaction.followup.send(
                "Tickets are not configured. Ask an administrator to run `/ticket-setup`.",
                ephemeral=True
            )

        existing = db.execute(
            "SELECT channel_id FROM tickets WHERE guild_id = ? AND owner_id = ?",
            (guild.id, interaction.user.id)
        ).fetchone()
        if existing:
            old_channel = guild.get_channel(existing[0])
            if old_channel:
                return await interaction.followup.send(
                    f"You already have an open ticket: {old_channel.mention}", ephemeral=True
                )
            db.execute("DELETE FROM tickets WHERE channel_id = ?", (existing[0],))
            db.commit()

        bot_member = guild.me
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                attach_files=True, embed_links=True
            ),
            staff_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_messages=True
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_channels=True
            )
        }
        try:
            channel = await guild.create_text_channel(
                name=f"{ticket_type.lower()}-{interaction.user.name}"[:90],
                category=category, overwrites=overwrites,
                reason=f"{ticket_type} ticket opened"
            )
            db.execute(
                "INSERT INTO tickets(channel_id, guild_id, owner_id, ticket_type, claimed_by) "
                "VALUES (?, ?, ?, ?, NULL)",
                (channel.id, guild.id, interaction.user.id, ticket_type)
            )
            db.commit()
            embed = make_embed(
                f"{ticket_type} Ticket",
                f"Welcome {interaction.user.mention}.\n\n"
                "Please explain how we can help. A staff member will assist you."
            )
            await channel.send(
                content=f"{interaction.user.mention} | {staff_role.mention}",
                embed=embed, view=TicketControls()
            )
            await interaction.followup.send(f"Your ticket has been created: {channel.mention}", ephemeral=True)
        except Exception:
            traceback.print_exc()
            await interaction.followup.send(
                "I couldn't create your ticket. Check the bot's permissions.", ephemeral=True
            )

    @discord.ui.button(label="Support", style=discord.ButtonStyle.secondary,
                       custom_id="emirati_ticket_support")
    async def support(self, interaction, button):
        await self.create_ticket(interaction, "Support")

    @discord.ui.button(label="Partner", style=discord.ButtonStyle.secondary,
                       custom_id="emirati_ticket_partner")
    async def partner(self, interaction, button):
        await self.create_ticket(interaction, "Partner")

    @discord.ui.button(label="Other", style=discord.ButtonStyle.secondary,
                       custom_id="emirati_ticket_other")
    async def other(self, interaction, button):
        await self.create_ticket(interaction, "Other")


class TicketControls(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.success,
                       custom_id="emirati_ticket_claim")
    async def claim(self, interaction, button):
        ticket = get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This ticket is not registered.", ephemeral=True)
        guild_id, owner_id, ticket_type, claimed_by = ticket
        config = get_guild_settings(guild_id)
        staff_role_id = config.get("ticket_staff_role")
        if not staff_role_id or not is_staff(interaction.user, staff_role_id):
            return await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)
        if claimed_by:
            return await interaction.response.send_message("This ticket has already been claimed.", ephemeral=True)
        db.execute("UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
                   (interaction.user.id, interaction.channel.id))
        db.commit()
        await interaction.response.send_message(f"Ticket claimed by {interaction.user.mention}.")

    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.danger,
                       custom_id="emirati_ticket_close")
    async def close(self, interaction, button):
        ticket = get_ticket(interaction.channel.id)
        if not ticket:
            return await interaction.response.send_message("This ticket is not registered.", ephemeral=True)
        guild_id, owner_id, ticket_type, claimed_by = ticket
        config = get_guild_settings(guild_id)
        staff_role_id = config.get("ticket_staff_role")
        if not staff_role_id:
            return await interaction.response.send_message("Ticket settings are missing.", ephemeral=True)
        if interaction.user.id != owner_id and not is_staff(interaction.user, staff_role_id):
            return await interaction.response.send_message(
                "Only the ticket owner or staff can close this ticket.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        try:
            # Send only the compact Ticket Closed embed; do not create or attach a transcript.
            log_id = config.get("ticket_log_channel")
            log_channel = interaction.guild.get_channel(log_id) if log_id else None
            if log_channel:
                embed = make_embed(
                    "Ticket Closed",
                    f"**Type:** {ticket_type}\n**Owner:** <@{owner_id}>\n"
                    f"**Closed by:** {interaction.user.mention}"
                )
                await log_channel.send(embed=embed)
            db.execute("DELETE FROM tickets WHERE channel_id = ?", (interaction.channel.id,))
            db.commit()
            await interaction.followup.send("Ticket closed. Closing channel.", ephemeral=True)
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except Exception:
            traceback.print_exc()
            if not interaction.is_expired():
                await interaction.followup.send("There was an error closing this ticket. Check CMD.", ephemeral=True)


@bot.tree.command(name="ticket-setup", description="Configure the Emirati ticket system")
@app_commands.describe(
    panel_channel="Channel where the ticket panel will be posted",
    ticket_category="Category where private tickets will be created",
    staff_role="Role that handles tickets",
    log_channel="Channel where ticket-closed embeds will be sent"
)
async def ticket_setup(interaction: discord.Interaction,
                       panel_channel: discord.TextChannel,
                       ticket_category: discord.CategoryChannel,
                       staff_role: discord.Role,
                       log_channel: discord.TextChannel):
    if interaction.guild is None:
        return await interaction.response.send_message("Use this command inside your server.", ephemeral=True)
    me = interaction.guild.me
    if not me.guild_permissions.manage_channels:
        return await interaction.response.send_message("I need Manage Channels permission.", ephemeral=True)
    for channel, label in ((panel_channel, "panel"), (log_channel, "ticket log")):
        perms = channel.permissions_for(me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return await interaction.response.send_message(
                f"I need View Channel, Send Messages, and Embed Links in the {label} channel.",
                ephemeral=True
            )
    update_guild_settings(
        interaction.guild.id,
        ticket_panel_channel=panel_channel.id,
        ticket_category=ticket_category.id,
        ticket_staff_role=staff_role.id,
        ticket_log_channel=log_channel.id
    )
    panel_embed = make_embed(
        "Support & Partnerships",
        "Need a hand or want to team up with us? Choose an option below and a private ticket will be opened just for you.\n\n"
        "**Support**\nQuestions, problems or general help.\n\n"
        "**Partner**\nPartnership and collaboration requests.\n\n"
        "**Other**\nAnything that doesn't fit the options above."
    )
    await panel_channel.send(embed=panel_embed, view=TicketPanel())
    await interaction.response.send_message(
        "**Emirati Ticket setup saved!**\n"
        f"Panel: {panel_channel.mention}\nCategory: **{ticket_category.name}**\n"
        f"Staff: {staff_role.mention}\nTicket logs: {log_channel.mention}",
        ephemeral=True
    )


# -------------------- ERROR HANDLING --------------------
@welcome_setup.error
@welcome_test.error
@welcome_status.error
@ticket_setup.error
@say_command.error
async def admin_command_error(interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Only server administrators can use this command."
    else:
        traceback.print_exception(type(error), error, error.__traceback__)
        message = "The command failed. Check the CMD window for details."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


_commands_synced = False
_sync_lock = asyncio.Lock()
# Keep command templates so a server joined later can receive the same commands
# even after the legacy global command set has been cleared.
_command_templates = [copy.copy(command) for command in bot.tree.get_commands()]


async def sync_guild_commands(guild: discord.Guild):
    """Replace the guild's remote command list with exactly this bot's commands."""
    bot.tree.clear_commands(guild=guild)
    for template in _command_templates:
        bot.tree.add_command(copy.copy(template), guild=guild, override=True)

    synced = await bot.tree.sync(guild=guild)
    names = sorted(command.name for command in synced)
    print(
        f"Guild sync complete for {guild.name}: {len(names)} commands "
        f"({', '.join('/' + name for name in names)})"
    )
    expected = {"welcome-setup", "welcome-test", "welcome-status", "ticket-setup", "say", "joinvc", "leave", "streak-setup"}
    missing = expected.difference(names)
    if missing:
        raise RuntimeError(
            "Discord did not register these commands: " + ", ".join(sorted(missing))
        )


async def remove_global_command_duplicates():
    """Bulk-overwrite the global command list with empty so only guild copies remain."""
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync()
    print("Legacy global slash commands cleared to prevent duplicate entries.")


@bot.event
async def on_ready():
    global _commands_synced
    async with _sync_lock:
        print("====================================")
        print(f"EMIRATI BOT ONLINE AS {bot.user}")
        if not _commands_synced:
            sync_succeeded = True
            # First create exactly one guild-scoped copy of every command.
            for guild in bot.guilds:
                try:
                    await sync_guild_commands(guild)
                except Exception:
                    sync_succeeded = False
                    print(f"Could not sync slash commands to {guild.name}:")
                    traceback.print_exc()

            # Then remove legacy global copies, which were causing duplicates.
            try:
                await remove_global_command_duplicates()
            except Exception:
                sync_succeeded = False
                print("Could not clear old global command copies:")
                traceback.print_exc()
            _commands_synced = sync_succeeded
        else:
            print("Slash commands already synced this session; skipping duplicate sync.")

        print("Commands: /welcome-setup, /welcome-test, /welcome-status, /ticket-setup, /say, /joinvc, /leave, /streak-setup")
        print(f"Server Members Intent enabled in code: {bot.intents.members}")
        print("Enable Server Members Intent and Message Content Intent in Developer Portal > Bot > Privileged Gateway Intents.")
        print("====================================")


@bot.event
async def on_guild_join(guild):
    try:
        await sync_guild_commands(guild)
    except Exception:
        print(f"Could not sync slash commands to newly joined server {guild.name}:")
        traceback.print_exc()


bot.run(TOKEN)
