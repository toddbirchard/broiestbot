"""Usage hints for commands sent without the argument they need."""

from html import escape
from typing import Dict, Optional, Tuple

from emoji import emojize

# Command `type` -> what to type after the command, and an example where one suits every command of that type.
# Keyed by type rather than name, since names live in the `commands` table and several can share a type.
# Types whose handler accepts a missing argument (`nexttv`, `predict`, `remindme`, etc.) don't belong here.
COMMAND_ARGUMENTS: Dict[str, Tuple[str, Optional[str]]] = {
    "bachcount": ("bachelor cliche", "journey"),
    "define": ("word", "loser"),
    "entranslation": ("words to translate", None),
    "imdb": ("movie", "shrek 2"),
    "lyrics": ("song", "mr brightside"),
    "nsfw": ("whatever ur into", None),
    "sms": ("message", "get in here"),
    "stock": ("ticker", "TSLA"),
    "streamingshow": ("show", "the sopranos"),
    "urban": ("word", "jawn"),
    "weather": ("city or zip", "philadelphia"),
    "wiki": ("topic", "sumo"),
}


def command_usage(cmd_type: str, command: Optional[str], user_name: Optional[str]) -> Optional[str]:
    """
    Explain what to type after a command which was sent without its required argument.

    :param str cmd_type: `Type` of command triggered by a user.
    :param Optional[str] command: Name of the command, as the user typed it.
    :param Optional[str] user_name: User who triggered the command.

    :returns: Optional[str] — None when commands of this type don't require an argument.
    """
    if cmd_type not in COMMAND_ARGUMENTS:
        return None
    placeholder, example = COMMAND_ARGUMENTS[cmd_type]
    trigger = f"!{escape((command or cmd_type).lower())}"
    hint = f"{trigger} &lt;{placeholder}&gt;"
    if example:
        hint += f" (like {trigger} {example})"
    tag = f"@{user_name} " if user_name else ""
    return emojize(":warning:", language="en") + f" {tag}u forgot the important part bro, try {hint}"
