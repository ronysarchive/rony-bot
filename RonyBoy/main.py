import discord
from discord.ext import commands
import logging
from dotenv import load_dotenv
import os

# ----------------- CONFIG -----------------
STARBOARD_CHANNEL_ID = 123456789012345678  # <-- put your #starboard channel ID here
STAR_THRESHOLD = 3  # how many ⭐ needed
STAR_EMOJI = "⭐"  # change if you use a custom emoji
# ------------------------------------------

# If you left the placeholder, treat it as unset so we auto-create/find the channel
if STARBOARD_CHANNEL_ID == 123456789012345678:
    STARBOARD_CHANNEL_ID = None

load_dotenv()
token = os.getenv('DISCORD_TOKEN')

handler = logging.FileHandler(filename='discord.log', encoding='utf-8', mode='w')

# Intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.reactions = True  # needed for reaction events (starboard)

bot = commands.Bot(command_prefix='!', intents=intents)

# Map original_message_id -> starboard_message_id (in-memory; resets on restart)
posted: dict[int, int] = {}


def build_embed(msg: discord.Message, count: int) -> discord.Embed:
    e = discord.Embed(description=msg.content or "", color=discord.Color.gold())
    e.set_author(name=msg.author.display_name, icon_url=msg.author.display_avatar.url)
    e.add_field(name="Jump to message", value=f"[Click here]({msg.jump_url})", inline=False)
    # show first image attachment if present
    for a in msg.attachments:
        if a.content_type and a.content_type.startswith("image/"):
            e.set_image(url=a.url)
            break
    e.set_footer(text=f"{STAR_EMOJI} {count} • in #{msg.channel.name}")
    return e


async def get_star_count(message: discord.Message) -> int:
    """Count the STAR_EMOJI reactions on a message."""
    for r in message.reactions:
        if (isinstance(r.emoji, str) and r.emoji == STAR_EMOJI) or (str(r.emoji) == STAR_EMOJI):
            return r.count
    return 0


@bot.event
async def on_ready():
    print(f"I'm Ready, {bot.user.name}")

    # Auto-find or create a #starboard channel if no explicit ID was set
    global STARBOARD_CHANNEL_ID
    for guild in bot.guilds:
        # If user provided a real channel ID, and it exists, use it
        if isinstance(STARBOARD_CHANNEL_ID, int):
            ch = guild.get_channel(STARBOARD_CHANNEL_ID)
            if ch:
                print(f"Using provided starboard channel in {guild.name}: {ch.id}")
                continue  # keep using the provided ID for this run

        # Otherwise find by name or create
        channel = discord.utils.get(guild.text_channels, name="starboard")
        if channel is None:
            # Requires Manage Channels permission
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(read_messages=True, send_messages=False)
            }
            channel = await guild.create_text_channel("starboard", overwrites=overwrites)
            print(f"Created starboard channel in {guild.name}: {channel.id}")
        else:
            print(f"Found starboard channel in {guild.name}: {channel.id}")

        # Save the channel ID (note: one global; last guild processed wins)
        STARBOARD_CHANNEL_ID = channel.id


@bot.event
async def on_member_join(member: discord.Member):
    try:
        await member.send(f"Welcome to the server {member.name}")
    except discord.Forbidden:
        pass


@bot.event
async def on_message(message: discord.Message):
    if message.author == bot.user:
        return
    # keep commands working if you add them later
    await bot.process_commands(message)

@bot.command(name="poll")
async def poll(ctx, *, question: str):
    embed = discord.Embed(title="New Poll", description=question, color=discord.Color.gold())
    msg = await ctx.send(embed=embed)
    await msg.add_reaction("👍")
    await msg.add_reaction("👎")


# ======== STARBOARD HANDLERS ========

@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    # only track the star emoji
    if str(payload.emoji) != STAR_EMOJI:
        return
    # ignore bot reactions
    if payload.member and payload.member.bot:
        return
    # ignore reactions inside the starboard channel itself
    if isinstance(STARBOARD_CHANNEL_ID, int) and payload.channel_id == STARBOARD_CHANNEL_ID:
        return

    guild: Optional[discord.Guild] = bot.get_guild(payload.guild_id)
    if guild is None:
        return

    channel = guild.get_channel(payload.channel_id) or await bot.fetch_channel(payload.channel_id)
    try:
        message = await channel.fetch_message(payload.message_id)
    except discord.NotFound:
        return

    count = await get_star_count(message)
    if count < STAR_THRESHOLD:
        return

    # find the starboard channel (use ID if set; otherwise try by name)
    sb_channel = (guild.get_channel(STARBOARD_CHANNEL_ID) if isinstance(STARBOARD_CHANNEL_ID, int) else
                  discord.utils.get(guild.text_channels, name="starboard")) or await bot.fetch_channel(
        STARBOARD_CHANNEL_ID)

    if message.id in posted:
        # update existing starboard post count/embed
        try:
            star_msg = await sb_channel.fetch_message(posted[message.id])
            await star_msg.edit(content=f"{STAR_EMOJI} **{count}** {message.channel.mention}",
                                embed=build_embed(message, count))
        except discord.HTTPException:
            pass
        return

    # create a new starboard post
    sent = await sb_channel.send(content=f"{STAR_EMOJI} **{count}** {message.channel.mention}",
                                 embed=build_embed(message, count))
    posted[message.id] = sent.id


@bot.event
async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent):
    if str(payload.emoji) != STAR_EMOJI:
        return

    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return

    # ignore reactions inside the starboard channel itself
    if isinstance(STARBOARD_CHANNEL_ID, int) and payload.channel_id == STARBOARD_CHANNEL_ID:
        return

    channel = guild.get_channel(payload.channel_id) or await bot.fetch_channel(payload.channel_id)
    try:
        message = await channel.fetch_message(payload.message_id)
    except discord.NotFound:
        return

    # if we posted it already, update (or delete) when stars drop
    if message.id in posted:
        # find the starboard channel (use ID if set; otherwise try by name)
        sb_channel = (guild.get_channel(STARBOARD_CHANNEL_ID) if isinstance(STARBOARD_CHANNEL_ID, int) else
                      discord.utils.get(guild.text_channels, name="starboard")) or await bot.fetch_channel(
            STARBOARD_CHANNEL_ID)
        count = await get_star_count(message)
        try:
            star_msg = await sb_channel.fetch_message(posted[message.id])
            if count < STAR_THRESHOLD:
                await star_msg.delete()
                del posted[message.id]
            else:
                await star_msg.edit(content=f"{STAR_EMOJI} **{count}** {message.channel.mention}",
                                    embed=build_embed(message, count))
        except discord.HTTPException:
            pass


# ====================================

bot.run(token, log_handler=handler, log_level=logging.DEBUG)
