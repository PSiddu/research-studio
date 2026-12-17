"""Conservative per-request cost reservations for explicitly authorized runs."""
import math

# Standard pricing in USD per million tokens; GPT-6.2 Sol rates up to 272k input.
RATES = {"gpt-4.1-mini": (0.40, 0.10, 1.60), "gpt-6.2-sol": (2.00, 0.10, 10.00)}
SEARCH_INPUT_BOUND = {"gpt-4.1-mini": 8000, "gpt-6.2-sol": 128 * 1024}
REQUEST_FRAMING_ALLOWANCE = 8192


def estimate(model, *, input_tokens, output_tokens, searches, cached_input_tokens=0):
    if model not in RATES or min(input_tokens, output_tokens, searches, cached_input_tokens) < 0:
        raise ValueError("Unknown model or negative usage")
    if cached_input_tokens > input_tokens:
        raise ValueError("Cached input exceeds total input")
    if input_tokens > 272000 and model == "gpt-6.2-sol":
        raise ValueError("Long context requires different rates")
    inp, cached, out = RATES[model]
    # Reasoning tokens are included in output tokens and must not be added.
    return ((input_tokens - cached_input_tokens) * inp + cached_input_tokens * cached
            + output_tokens * out) / 1_000_000 + searches * 0.01


def reservation_microdollars(model, request_bytes, output_limit, searches):
    if model not in RATES or request_bytes < 0:
        raise ValueError("Unknown model or negative request size")
    # Reserve the encoded text, server framing, and the hosted search context.
    input_bound = request_bytes + REQUEST_FRAMING_ALLOWANCE + SEARCH_INPUT_BOUND[model] * searches
    return math.ceil(estimate(model, input_tokens=input_bound,
                              output_tokens=output_limit, searches=searches) * 1_000_000)
