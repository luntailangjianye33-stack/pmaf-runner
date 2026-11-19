"""One source-screening policy for every forecaster in this release."""
from pathlib import Path
from .accounts import digest, json_bytes

MODEL = {'provider': 'OpenAI', 'api_model_id': 'gpt-6.1-sol'}
MAX_BYTES = 96000
OUTPUT_TOKENS = 1024
TIMEOUT_SECONDS = 120


def policy():
    # Normalize line endings so Windows and Linux bind the same policy.
    source = Path(__file__).with_name('source_reviewer.py').read_text(encoding='utf-8')
    return {'version': 'common-source-review-v1', 'model': dict(MODEL),
            'max_bytes': MAX_BYTES, 'output_tokens': OUTPUT_TOKENS,
            'timeout_seconds': TIMEOUT_SECONDS, 'generation_settings': {},
            'source_reviewer_sha256': digest(source.encode('utf-8')),
            'fallback': 'none', 'purpose': 'prohibited-source screening only'}


def fingerprint():
    return digest(json_bytes(policy()))


def verify_binding(config, activation, acceptance=None):
    expected = fingerprint()
    if config.get('source_review_policy_sha256') != expected:
        raise ValueError('Runtime source-review policy missing or changed')
    if activation.get('source_review_policy_sha256') != expected:
        raise ValueError('Activation source-review policy missing or changed')
    if acceptance is not None and (not acceptance or any(
            row.get('source_review_policy_sha256') != expected for row in acceptance)):
        raise ValueError('Repeat acceptance with the common source-review policy')


def make_reviewer(*, transport, reserve, settle, supplied_material=None):
    from .source_reviewer import SourceReviewer
    return SourceReviewer(model=MODEL, transport=transport, reserve=reserve, settle=settle,
                          max_bytes=MAX_BYTES, supplied_material=supplied_material,
                          output_tokens=OUTPUT_TOKENS, timeout_seconds=TIMEOUT_SECONDS,
                          policy_sha256=fingerprint())
