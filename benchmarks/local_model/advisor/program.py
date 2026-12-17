import json

from rrotor import Result

INSTRUCTIONS = """Infer one sequence of operations that transforms each input into its output.
Apply operations from left to right. You may repeat an operation. Available operations:
reverse reverses the list, unique keeps the first occurrence of each value,
sort sorts ascending, inc adds one, double multiplies each value by two,
even keeps even values, drop_first and drop_last remove one element.
Find the shortest sequence you can. Never repeat a failed proposal.
Respond with ONLY a JSON array of 1 to 5 operation names, no prose or markdown.
"""


def propose(ctx, inputs):
    prompt = INSTRUCTIONS
    if inputs.get("saved_operation"):
        prompt += 'You may also use "saved" for the previously verified sequence listed below. Prefer reuse.\n'
    prompt += json.dumps(inputs)
    reply = ctx.local_model(prompt, max_tokens=128)
    try:
        return Result.done(json.loads(reply))
    except ValueError:
        return Result.done({"invalid": reply})
