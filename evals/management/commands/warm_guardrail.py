"""Makes one input classifier call, so the first visitor after a deploy does not pay for a cold schema (story 17.3,
AD-45).

The first call with a new structured-output schema is slower than the rest; the deploy script runs this once, after the
migrations, and goes on whatever it prints. It waits up to `TIMEOUT_SECONDS`, longer than a visitor's call, so the cold
call completes. A long quiet spell may let the schema go cold again; then the first visitor's call can fall open. The
question is a fixed, harmless one of this command's own, never a visitor's. It prints the verdict, the failure's kind,
the time and the call's tokens: never a text. The call is not a message, so it adds nothing to the month's spend (AD-7):
the classifier's prompt once, of the cheap model, per deploy. `cache written` or `cache read` above zero says the
provider cached the prompt (AD-49).

Exit code 0 when the classifier gave a verdict; 1 when it fell open (the deploy logs that and goes on).

It lives in `evals`, like `guard_report`, since only the layers above the adapters may build one (AD-1).
"""

import time

from django.core.management.base import BaseCommand, CommandError

from config.wiring import build_classifier

QUESTION = 'What kind of projects does Nestor work on?'
# A cold first call may take longer than a visitor's 1.5 s: the warm-up waits for it, so the schema is warm after it
TIMEOUT_SECONDS = 15


class Command(BaseCommand):
    help = 'Makes one input classifier call to warm up its schema after a deploy; prints the verdict, never a text.'

    def handle(self, *args, **options):
        try:
            classifier = build_classifier(timeout=TIMEOUT_SECONDS)
        except Exception as error:  # A missing key or prompt: named by its class, never its message
            raise CommandError(f'the input classifier cannot be built: {type(error).__name__}') from None
        started = time.monotonic()
        classification = classifier.classify(QUESTION, {})
        elapsed_ms = round((time.monotonic() - started) * 1000)
        usage = classification.usage
        tokens = (
            'no response'
            if usage is None
            else f'{usage.input_tokens} uncached in, {usage.cache_write_tokens} cache written, '
            f'{usage.cache_read_tokens} cache read, {usage.output_tokens} out'
        )
        if classification.failure is not None:
            raise CommandError(
                f'the input classifier fell open ({classification.failure}) after {elapsed_ms} ms; {tokens}'
            )
        self.stdout.write(f'input classifier: {classification.verdict} in {elapsed_ms} ms; {tokens}')
