"""Splits `knowledge/` into the chunks the retrieval index will hold (story 5.1; the ingestion itself is story 5.2).

    python manage.py ingest_knowledge --dry-run

`--dry-run` lists every chunk (id, title, language and estimated tokens) and the totals, so Nestor reviews what would
be indexed before anything is embedded. It reads only the files: no provider call, no database query. A file without
front matter, an unknown key, a rule that matches nothing or two chunks with one id stop it with exit 1.
"""

from django.core.management.base import BaseCommand, CommandError

from assistant.persistence.knowledge_files import KNOWLEDGE_DIR, KnowledgeError, load_chunks


class Command(BaseCommand):
    help = 'List the chunks knowledge/ splits into (--dry-run). The ingestion into pgvector arrives in story 5.2.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='list the chunks and totals; write nothing')

    def handle(self, *args, dry_run=False, **options):
        if not dry_run:
            raise CommandError('Only --dry-run exists for now: the ingestion into pgvector arrives in story 5.2')
        try:
            chunks = load_chunks(KNOWLEDGE_DIR)
        except KnowledgeError as error:
            raise CommandError(str(error)) from None
        for chunk in chunks:
            self.stdout.write(f'{chunk.id}\t{chunk.title}\t{chunk.language}\t{chunk.tokens}')
        files = len({chunk.source for chunk in chunks})
        tokens = sum(chunk.tokens for chunk in chunks)
        by_language = ', '.join(
            f'{language} {sum(1 for chunk in chunks if chunk.language == language)}'
            for language in sorted({chunk.language for chunk in chunks})
        )
        self.stdout.write(
            f'Total: {len(chunks)} chunks from {files} files ({by_language}), about {tokens} tokens (estimated)'
        )
