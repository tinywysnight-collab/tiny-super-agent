from datetime import datetime
from zoneinfo import ZoneInfo


async def convert(arguments: dict[str, str]) -> dict[str, str]:
    local_time = datetime.fromisoformat(arguments["time"])
    instant = local_time.replace(tzinfo=ZoneInfo(arguments["source_zone"]))
    target = arguments["target_zone"]
    return {
        "local_time": instant.astimezone(ZoneInfo(target)).strftime("%Y-%m-%d %H:%M"),
        "timezone": target,
    }


tool = {
    "label": "Time zone converter",
    "description": "Convert a local date and time between two IANA time zones.",
    "parameters": {
        "type": "object",
        "properties": {
            "time": {"type": "string", "description": "Local date and time as YYYY-MM-DD HH:MM"},
            "source_zone": {"type": "string", "description": "Source IANA time zone"},
            "target_zone": {"type": "string", "description": "Target IANA time zone"},
        },
        "required": ["time", "source_zone", "target_zone"],
    },
    "call": convert,
}
