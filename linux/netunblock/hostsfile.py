"""The Discord hosts-file block (port of upstream's SetDiscordFix): main Discord names -> Cloudflare."""
import os
import tempfile

BEGIN = "# NetUnblock-Discord BEGIN"
END = "# NetUnblock-Discord END"
DISCORD_IP = "104.16.0.1"
DISCORD_HOSTS = (
    "discord.com", "discordapp.com", "gateway.discord.gg", "discord.gg",
    "cdn.discordapp.com", "media.discordapp.net", "images-ext-1.discordapp.net",
    "images-ext-2.discordapp.net", "updates.discord.com", "dl.discordapp.net",
    "status.discord.com", "latency.discord.media",
)


def has_block(text: str) -> bool:
    return BEGIN in text


def remove_block(text: str) -> str:
    a = text.find(BEGIN)
    if a < 0:
        return text
    b = text.find(END, a)
    b = len(text) if b < 0 else b + len(END)
    return (text[:a].rstrip("\n") + "\n" + text[b:].lstrip("\n")).rstrip("\n") + "\n"


def with_block(text: str, on: bool) -> str:
    text = remove_block(text)
    if not on:
        return text
    lines = [BEGIN] + ["%s %s" % (DISCORD_IP, h) for h in DISCORD_HOSTS] + [END]
    return text.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n"


def apply(on: bool, path: str = "/etc/hosts") -> None:
    try:
        with open(path, encoding="utf-8") as f:
            old = f.read()
    except FileNotFoundError:
        old = ""
    new = with_block(old, on)
    if new == old:
        return
    st = os.stat(path) if os.path.exists(path) else None
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".hosts.netunblock.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)
        os.chmod(tmp, st.st_mode & 0o7777 if st else 0o644)
        if st:
            os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
