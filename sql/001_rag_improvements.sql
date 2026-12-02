-- DevDocs: RAG improvements migration
-- Run once in the Supabase SQL editor. Safe to re-run.
-- The app works without this file; it adds integrity and speed.

-- 1. Deleting a document also deletes its chunks (no orphan chunks).
alter table public.document_chunks
  drop constraint if exists document_chunks_document_id_fkey;

alter table public.document_chunks
  add constraint document_chunks_document_id_fkey
  foreign key (document_id) references public.documents (id)
  on delete cascade;

-- 2. Indexes for per-document deletes and filename lookups (re-upload replace).
create index if not exists document_chunks_document_id_idx
  on public.document_chunks (document_id);

create index if not exists documents_filename_idx
  on public.documents (filename);

-- 3. Remove orphan documents left behind by earlier failed uploads.
--    Run while no upload is in progress.
delete from public.documents d
where not exists (
  select 1 from public.document_chunks c where c.document_id = d.id
);

-- 4. OPTIONAL: approximate-nearest-neighbour index for fast similarity search.
--    Only worth it once you have many thousands of chunks. If this fails with
--    "column does not have dimensions", the embedding column is declared as
--    plain `vector`; skip this step.
-- create index if not exists document_chunks_embedding_hnsw_idx
--   on public.document_chunks using hnsw (embedding vector_cosine_ops);
