# data/

Reference data for Nadi lives here and is baked into the Docker image.
Only `data/runtime/` is mounted as the `nadi-data` volume (SQLite file, temporary uploads).
Never put real patient data or real prescriptions in this directory; only fictional, self-made content.
Do not put reference files in `data/runtime/`: a stale volume would shadow updated data.
