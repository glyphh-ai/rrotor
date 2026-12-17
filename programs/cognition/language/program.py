"""One frozen-model call. The only message is the user's request."""

from rrotor import Result


def fire(ctx, inputs):
    text = ctx.local_model(inputs["prompt"], max_tokens=4096)
    return Result.done({"signal": {"text": text}})
