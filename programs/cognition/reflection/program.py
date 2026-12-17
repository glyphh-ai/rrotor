"""Feed the last draft back to the same model with the unchanged request."""

from rrotor import Result


def fire(ctx, inputs):
    memory = inputs["memory"]
    last = next(name for name in reversed(memory["path"]) if "text" in memory["signals"][name])
    draft = memory["signals"][last]["text"]
    prompt = inputs["prompt"]
    text = ctx.local_model(prompt, turns=[(draft, prompt)], max_tokens=4096)
    return Result.done({"signal": {"text": text, "unchanged": draft == text}})
