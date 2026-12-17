"""Empties the answer cache by hand (FR118, AD-50, AD-51; story 20.2).

    python manage.py clear_answer_cache

It deletes every entry under the answer cache's prefix, by SCAN and DEL through `persistence/cache_store`, and nothing
else: the query embeddings and the rate limits stay. It never calls `clear()`, which would flush the whole Redis
database. It prints how many answers it removed; when the cache cannot be reached it exits with status 1 and the
error's kind, never a key. `ingest_knowledge` runs the same deletion when the index version changes.
"""

from django.core.management.base import BaseCommand, CommandError

from assistant.persistence.cache_store import ANSWER_PREFIX, CacheFailed, CacheStore


class Command(BaseCommand):
    help = 'Empty the answer cache, leaving the query embeddings and the rate limits alone.'
    requires_system_checks = []

    def handle(self, *args, **options):
        try:
            removed = CacheStore().delete_prefix(ANSWER_PREFIX)
        except CacheFailed as failed:
            raise CommandError(
                f'The answer cache could not be emptied ({failed.kind}); nothing was confirmed'
            ) from None
        self.stdout.write(f'{removed} cached answers removed')
