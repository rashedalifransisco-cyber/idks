EMIRATI BOT — VOICE + DAILY ACTIVITY STREAKS

Included features
- Existing Emirati welcome, leave logs, ticket panel, /say and Administrator/server-owner access.
- /joinvc: joins the voice channel the command user is currently in.
- /leave: disconnects from the voice channel.
- /streak-setup: choose the text channel where daily activity streaks are counted.
- Every non-bot member message in that channel qualifies: plain text, Unicode/custom emoji, Discord stickers, image, GIF, video, or file attachment.
- One streak increase per member per Dubai calendar day. Multiple messages on the same day do not create duplicate increases.
- Consecutive daily activity increases the count; if a day is missed, the next check-in starts at 1.
- The streak card uses Emirati burgundy styling, member avatar, streak count, next 7-day milestone, and previews an attached image or supported sticker where possible.

Install
1. Use Python 3.10 or newer.
2. Install dependencies: python -m pip install -r requirements.txt
3. Set DISCORD_TOKEN as an environment variable for cloud hosting. Locally, if it is absent, h.py asks for the token privately.
4. Set EMIRATI_DB_PATH to the persistent database path on your host. Keep and back up your existing emirati_bot.db before upgrading.

Discord Developer Portal
- Enable Server Members Intent for welcome/leave events.
- Enable Message Content Intent so the bot receives message content and processes activity in the selected streak channel.
- The bot needs View Channel, Send Messages, Embed Links in the streak channel.
- The bot needs Connect and Speak permissions in voice channels for /joinvc.
- The bot invite must include the bot and applications.commands scopes.

Commands
/welcome-setup
/welcome-test
/welcome-status
/ticket-setup
/say
/joinvc
/leave
/streak-setup

Important
- The streak system counts once per user per Dubai calendar day.
- All member messages in the configured channel count, including stickers and image/file-only messages. Bot and webhook messages are ignored.
- For cloud hosting, use an always-on worker plan and persistent storage. Set EMIRATI_DB_PATH=/data/emirati_bot.db if your host mounts a persistent volume at /data, and copy your existing database there.
- Never put your Discord token in source code, screenshots, or a public repository. If it has been exposed, reset it in the Developer Portal.
