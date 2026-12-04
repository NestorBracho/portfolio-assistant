"""Brings the `KnowledgeChunk` table in line with the chunks of `knowledge/`, idempotently (FR15, FR16, ADR 8).

A chunk is embedded when its id is new, its hash changed or its row was embedded with another model. A chunk whose
hash and model match but whose file, title, language, URL, text or tool keys (case slug, stack areas; AD-30) differ
has its row updated without a new embedding. A row whose id the files no longer produce is deleted. Every embedding
is computed before the first write, and every write happens in one transaction, so a failure leaves the previous
index as it was. A run with nothing to do calls no provider and writes no row.

The embedder is anything with `embed_documents(texts) -> (vectors, Usage)`: `VoyageEmbeddings`, or the fake in tests.
"""

import hashlib
from dataclasses import dataclass

from django.db import transaction

from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.voyage_embeddings import EmbeddingError

# The fields a chunk sets on its row besides the embedding, as (field, function of the chunk)
_METADATA = (
    ('file', lambda chunk: chunk.source),
    ('title', lambda chunk: chunk.title),
    ('language', lambda chunk: chunk.language),
    ('url', lambda chunk: chunk.url or ''),
    ('text', lambda chunk: chunk.text),
    ('case_slug', lambda chunk: chunk.case or ''),
    ('stack_areas', lambda chunk: list(chunk.areas)),
)


@dataclass(frozen=True)
class Report:
    """What a sync did: the ids in each group, the tokens embedded and the resulting index version."""

    added: tuple[str, ...]
    changed: tuple[str, ...]
    removed: tuple[str, ...]
    unchanged: tuple[str, ...]
    tokens: int
    index_version: str


def index_version(chunks, model):
    """SHA-256 hex of every chunk's `id<TAB>hash`, sorted one per line, then the embedding model."""
    lines = sorted(f'{chunk.id}\t{chunk.hash}' for chunk in chunks)
    return hashlib.sha256('\n'.join([*lines, model]).encode()).hexdigest()


@dataclass(frozen=True)
class _StoredChunk:
    id: str
    hash: str


@dataclass(frozen=True)
class StoredIndex:
    """The index the table holds: its version, as `index_version` computes it, and the model its rows were embedded
    with."""

    version: str
    model: str


def stored_index():
    """The index the rows in the table make up, in one query; None when the table is empty. Raises `ValueError` when
    the rows were embedded with more than one model."""
    rows = list(KnowledgeChunk.objects.values_list('id', 'content_hash', 'embedding_model'))
    if not rows:
        return None
    models = sorted({model for _, _, model in rows})
    if len(models) > 1:
        raise ValueError(f'the index holds rows embedded with several models: {", ".join(models)}')
    version = index_version([_StoredChunk(row_id, row_hash) for row_id, row_hash, _ in rows], models[0])
    return StoredIndex(version=version, model=models[0])


def stored_index_version():
    """The index version of the rows in the table, computed by `index_version` as for the chunks that produced them;
    None when the table is empty. Raises `ValueError` when the rows were embedded with more than one model."""
    stored = stored_index()
    return None if stored is None else stored.version


def embedding_input(chunk):
    """What is embedded for a chunk: its title, a blank line and its text, as its token estimate counts them."""
    return f'{chunk.title}\n\n{chunk.text}'


def sync(chunks, embedder, model) -> Report:
    """Makes the table hold exactly `chunks`, embedded with `model`. Raises whatever the embedder raises, having
    written nothing."""
    rows = {row.id: row for row in KnowledgeChunk.objects.defer('embedding')}
    to_embed = [
        chunk
        for chunk in chunks
        if chunk.id not in rows or rows[chunk.id].content_hash != chunk.hash or rows[chunk.id].embedding_model != model
    ]
    embed_ids = {chunk.id for chunk in to_embed}
    to_update = [
        chunk
        for chunk in chunks
        if chunk.id in rows
        and chunk.id not in embed_ids
        and any(getattr(rows[chunk.id], name) != value(chunk) for name, value in _METADATA)
    ]
    wanted = {chunk.id for chunk in chunks}
    removed = sorted(row_id for row_id in rows if row_id not in wanted)

    tokens = 0
    vectors = {}
    if to_embed:
        embedded, usage = embedder.embed_documents([embedding_input(chunk) for chunk in to_embed])
        if len(embedded) != len(to_embed):
            raise EmbeddingError(f'the embedder returned {len(embedded)} vectors for {len(to_embed)} texts')
        vectors = {chunk.id: vector for chunk, vector in zip(to_embed, embedded, strict=True)}
        tokens = usage.input_tokens

    with transaction.atomic():
        if removed:
            KnowledgeChunk.objects.filter(id__in=removed).delete()
        for chunk in [*to_embed, *to_update]:
            row = rows.get(chunk.id) or KnowledgeChunk(id=chunk.id)
            for name, value in _METADATA:
                setattr(row, name, value(chunk))
            row.content_hash = chunk.hash
            row.embedding_model = model
            if chunk.id in vectors:
                row.embedding = vectors[chunk.id]
            if chunk.id in rows:
                # A row loaded without its embedding saves only the fields it loaded, plus the new embedding if set
                row.save()
            else:
                row.save(force_insert=True)

    touched = {chunk.id for chunk in [*to_embed, *to_update]}
    return Report(
        added=tuple(chunk.id for chunk in to_embed if chunk.id not in rows),
        changed=tuple(chunk.id for chunk in chunks if chunk.id in rows and chunk.id in touched),
        removed=tuple(removed),
        unchanged=tuple(chunk.id for chunk in chunks if chunk.id not in touched),
        tokens=tokens,
        index_version=index_version(chunks, model),
    )
