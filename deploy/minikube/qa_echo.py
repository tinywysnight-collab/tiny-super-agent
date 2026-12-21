"""Read-only wheel used for the managed distribution trial."""


async def echo(arguments):
    return {"text": arguments["text"]}


tool = {
    "label": "QA echo",
    "description": "Echo the trial marker without external effects.",
    "parameters": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    },
    "call": echo,
}
