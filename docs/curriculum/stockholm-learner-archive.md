# Stockholm staging learner textbook archive

Use the existing Stockholm staging media bucket under `curriculum/reviewed-siyavula/v1/`. The archive keeps the 28 reviewed learner editions (20 PDF, 8 EPUB), grouped by curriculum, grade, subject and language. Books stay unmodified. The job checks exact upstream SHA-256 and byte lengths, uses conditional writes, and checks encrypted object heads and unsigned denial. The inventory in `manifests/` is written only after all 28 have passed. Hash-addressed keys prevent replacing a different edition and make a completed run safe to repeat.

No materials are served to students by uploading these objects. No bucket permissions, Django catalogue, AI source index or ECS service are changed. Teacher materials are intentionally omitted. DBE and DHET/SWGC papers and memoranda remain publisher links, not a mirrored S3 collection, until material-specific rights are verified. Original credits and CC licence notices remain intact.
