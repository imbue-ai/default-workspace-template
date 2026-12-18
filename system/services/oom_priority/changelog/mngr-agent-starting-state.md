A chat or worker that mngr is still creating (`STARTING`) is never stopped to free memory, even with `--force`, and the memory listing does not offer it, since a stop would break its create.
